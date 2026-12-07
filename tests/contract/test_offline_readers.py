"""Contract tests for deterministic, read-only offline project readers."""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import sqlite3
import stat
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol, runtime_checkable
from unittest import mock

from boardbringup.eda.offline import Eprj2Reader, Eprj3Reader, read_project
from boardbringup.eda.ports import ProjectReader
from boardbringup.ir.models import BoardSelector, RawBoard
from boardbringup.ir.normalize import normalize_raw_board

_STRUCTURE = {
    "boards": {"board-1": {"uuid": "board-1", "title": "SyntheticBoard"}},
    "schematics": {"sch-1": {"uuid": "sch-1", "title": "SyntheticSchematic"}},
    "sheets": {},
    "pcbs": {
        "pcb-alpha": {"uuid": "pcb-alpha", "title": "SyntheticBoard"},
        "pcb-beta": {"uuid": "pcb-beta", "title": "SecondBoard"},
    },
    "panels": {},
    "owner": {"team": "synthetic"},
}

_PCB_LINES = [
    '{"type":"NET","name":"GND","pad_ids":["P1"]}',
    '{"type":"NET","name":"VCC","pad_ids":["P2"]}',
    '{"type":"PAD","id":"P1","layer":"TopLayer","x":100,"y":200,"width":10,'
    '"height":10,"net":"GND","pad_type":"TEST"}',
    '{"type":"PAD","id":"P2","layer":"TopLayer","x":300,"y":400,"width":8,'
    '"height":8,"net":"VCC"}',
    '{"type":"TRACK","id":"T1","net":"GND","layer":"TopLayer",'
    '"start":[100,200],"end":[300,200],"width":6}',
    '{"type":"UNKNOWN_PRIMITIVE","id":"U1","payload":{"nested":true}}',
    '{"type":"PAD","id":"BROKEN","layer":"TopLayer"}',
    "this line is not json",
]


@runtime_checkable
class _ReaderContract(Protocol):
    """Runtime-checkable mirror of the structural ``ProjectReader`` contract."""

    def read(self, project: Path, selector: BoardSelector) -> RawBoard: ...


@contextmanager
def _simulated_symlink_entry(path: Path) -> Iterator[None]:
    """Pretend ``path`` is a symlink when the host forbids real link creation."""

    link_info = os.stat_result((stat.S_IFLNK | 0o777, 0, 0, 0, 0, 0, 0, 0, 0, 0))
    real_lstat = Path.lstat

    def fake_lstat(candidate: Path) -> os.stat_result:
        if candidate == path:
            return link_info
        return real_lstat(candidate)

    with mock.patch.object(Path, "lstat", fake_lstat):
        yield


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _build_eprj2(root: Path) -> Path:
    database = root / "SyntheticProject.eprj2"
    connection = sqlite3.connect(str(database))
    try:
        connection.executescript(
            """
            CREATE TABLE db_versions (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE projects (
                uuid TEXT, name TEXT, branch_uuid TEXT, pcb_count INTEGER
            );
            CREATE TABLE project_structures (
                ticket INTEGER, branch_uuid TEXT, structure TEXT
            );
            CREATE TABLE history_data (id INTEGER PRIMARY KEY, payload TEXT);
            """
        )
        connection.execute(
            "INSERT INTO db_versions (key, value) VALUES (?, ?)",
            ("schema_version", "3"),
        )
        connection.execute(
            "INSERT INTO projects (uuid, name, branch_uuid, pcb_count) "
            "VALUES (?, ?, ?, ?)",
            ("project-1", "SyntheticProject", "branch-1", 2),
        )
        connection.execute(
            "INSERT INTO project_structures (ticket, branch_uuid, structure) "
            "VALUES (?, ?, ?)",
            (7, "branch-1", json.dumps(_STRUCTURE)),
        )
        connection.execute(
            "INSERT INTO history_data (id, payload) VALUES (?, ?)",
            (1, "synthetic-history"),
        )
        connection.commit()
    finally:
        connection.close()
    return database


def _build_eprj3(root: Path) -> tuple[Path, Path]:
    project = root / "SyntheticProject.eprj3"
    pcb_dir = project / "pcb"
    pcb_dir.mkdir(parents=True)
    manifest = {
        "name": "SyntheticProject",
        "unit": "mil",
        "pcbs": {
            "pcb-alpha": {
                "uuid": "pcb-alpha",
                "title": "SyntheticBoard",
                "path": "pcb/synthetic.epcb",
            },
        },
    }
    (project / "project.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8",
    )
    pcb = pcb_dir / "synthetic.epcb"
    pcb.write_text("\n".join(_PCB_LINES) + "\n", encoding="utf-8")
    return project, pcb


class ProjectReaderContractTest(unittest.TestCase):
    def test_readers_expose_the_project_reader_contract(self) -> None:
        for reader in (Eprj2Reader(), Eprj3Reader()):
            with self.subTest(reader=type(reader).__name__):
                self.assertIsInstance(reader, _ReaderContract)
                parameters = list(inspect.signature(reader.read).parameters)
                self.assertEqual(parameters, ["project", "selector"])
        protocol_parameters = list(inspect.signature(ProjectReader.read).parameters)
        self.assertEqual(protocol_parameters, ["self", "project", "selector"])
        self.assertEqual(
            list(inspect.signature(read_project).parameters), ["project", "selector"],
        )


class Eprj2ReaderContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.database = _build_eprj2(self.root)
        self.selector = BoardSelector(pcb_uuid="pcb-alpha", board_name="SyntheticBoard")

    def test_eprj2_read_is_read_only_and_deterministic(self) -> None:
        before = _sha256(self.database)
        directory_before = sorted(os.listdir(self.root))
        recorded: dict[str, object] = {}
        real_connect = sqlite3.connect

        def spy(database: str, *args: object, **kwargs: object) -> sqlite3.Connection:
            recorded["database"] = database
            recorded["uri"] = kwargs.get("uri")
            return real_connect(database, *args, **kwargs)

        with mock.patch(
            "boardbringup.eda.offline.eprj2.sqlite3.connect", side_effect=spy,
        ):
            first = read_project(self.database, self.selector)
            second = Eprj2Reader().read(self.database, self.selector)

        after = _sha256(self.database)
        self.assertEqual(before, after)
        self.assertEqual(sorted(os.listdir(self.root)), directory_before)
        uri = recorded["database"]
        self.assertIsInstance(uri, str)
        self.assertTrue(uri.startswith("file:"))
        self.assertTrue(uri.endswith("?mode=ro"))
        self.assertIs(recorded["uri"], True)

        self.assertEqual(first.completeness, "partial")
        self.assertEqual(first.source_kind, "offline_eprj2")
        self.assertEqual(first.board_name, "SyntheticBoard")
        self.assertEqual(first.pcb_uuid, "pcb-alpha")
        self.assertEqual(first, second)
        self.assertEqual(
            normalize_raw_board(first).snapshot_id,
            normalize_raw_board(second).snapshot_id,
        )

    def test_eprj2_does_not_fabricate_board_primitives(self) -> None:
        raw = Eprj2Reader().read(self.database, self.selector)
        self.assertEqual(raw.components, ())
        self.assertEqual(raw.nets, ())
        self.assertEqual(raw.pads, ())
        self.assertEqual(raw.tracks, ())
        self.assertEqual(raw.vias, ())
        self.assertEqual(raw.pours, ())
        self.assertEqual(raw.poured_regions, ())
        self.assertEqual(raw.fills, ())
        self.assertEqual(raw.regions, ())
        self.assertEqual(raw.ratlines, ())
        self.assertEqual(raw.testpoints, ())
        self.assertTrue(raw.opaque_records)
        self.assertTrue(any("partial" in warning for warning in raw.warnings))

    def test_eprj2_selector_matches_and_rejects_mismatches(self) -> None:
        matched = read_project(self.database, self.selector)
        self.assertEqual((matched.pcb_uuid, matched.board_name),
                         ("pcb-alpha", "SyntheticBoard"))

        by_uuid = read_project(self.database, BoardSelector(pcb_uuid="pcb-beta"))
        self.assertEqual((by_uuid.pcb_uuid, by_uuid.board_name),
                         ("pcb-beta", "SecondBoard"))

        by_name = Eprj2Reader().read(
            self.database, BoardSelector(board_name="SecondBoard"),
        )
        self.assertEqual(by_name.pcb_uuid, "pcb-beta")

        mismatches = (
            BoardSelector(board_name="MissingBoard"),
            BoardSelector(pcb_uuid="pcb-missing"),
            BoardSelector(pcb_uuid="pcb-alpha", board_name="SecondBoard"),
        )
        for selector in mismatches:
            with self.subTest(selector=selector), self.assertRaises(ValueError):
                Eprj2Reader().read(self.database, selector)

    def test_eprj2_missing_and_symlink_paths_are_rejected(self) -> None:
        missing = self.root / "Missing.eprj2"
        with self.assertRaises(FileNotFoundError):
            read_project(missing, BoardSelector())

        link = self.root / "Linked.eprj2"
        with _simulated_symlink_entry(link), self.assertRaises(ValueError):
            read_project(link, self.selector)

        with _simulated_symlink_entry(link), self.assertRaises(ValueError):
            Eprj2Reader().read(link, self.selector)

    def test_eprj2_rejects_non_sqlite_payload(self) -> None:
        corrupt = self.root / "Corrupt.eprj2"
        corrupt.write_text("not a sqlite database", encoding="utf-8")
        with self.assertRaises(ValueError):
            read_project(corrupt, BoardSelector())

        unsupported = self.root / "Board.board"
        unsupported.write_text("not a project", encoding="utf-8")
        with self.assertRaises(ValueError):
            read_project(unsupported, BoardSelector())


_MANIFEST_EPCB2_LINES = [
    '{"type":"LAYER","ticket":1,"id":"[\\"LAYER\\",1]"}'
    '||{"layerId":1,"layerName":"Top Layer"}|',
    '{"type":"NET","ticket":2,"id":"[\\"NET\\",\\"VCC\\"]"}'
    '||{"name":"VCC","netType":null}|',
    '{"type":"PAD","ticket":3,"id":"pad-main-1"}'
    '||{"layer":"TopLayer","net":"VCC","x":100,"y":200,"width":20,"height":20,'
    '"pad_type":"TEST"}|',
    '{"type":"LINE","ticket":4,"id":"line-main-1"}'
    '||{"layer":"TopLayer","net":"VCC","start":[100,200],"end":[300,200],'
    '"width":6}|',
    '{"type":"POLY","ticket":5,"id":"poly-main-1"}'
    '||{"layerId":11,"width":10,"path":[0,0,"L",0,800,1000,800]}|',
    '{"type":"REGION","ticket":6,"id":"region-main-1"}'
    '||{"layerId":11,"path":[0,0,"L"]}|',
]


def _build_manifest_project(root: Path) -> tuple[Path, Path, Path]:
    """Create ``<Proj>/<Proj>.eprj3`` plus a native pipe-delimited ``.epcb2``."""

    project = root / "SelfContained"
    pcb_dir = project / "pcb"
    pcb_dir.mkdir(parents=True)
    manifest = project / f"{project.name}.eprj3"
    manifest.write_text(
        json.dumps(
            {
                "name": project.name,
                "format": "folder",
                "unit": "mil",
                "profile": {
                    "pcbs": {
                        "pcb-main": {
                            "uuid": "pcb-main",
                            "title": "MainBoard",
                            "path": "pcb/MainBoard.epcb2",
                        },
                    },
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    pcb = pcb_dir / "MainBoard.epcb2"
    pcb.write_text("\n".join(_MANIFEST_EPCB2_LINES) + "\n", encoding="utf-8")
    return project, manifest, pcb


class Eprj3ManifestContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.project, self.manifest, self.pcb = _build_manifest_project(self.root)
        self.selector = BoardSelector(pcb_uuid="pcb-main", board_name="MainBoard")

    def test_native_manifest_reads_via_directory_and_manifest_path(self) -> None:
        by_directory = read_project(self.project, self.selector)
        by_manifest = read_project(self.manifest, self.selector)

        self.assertEqual(by_directory, by_manifest)
        self.assertEqual(by_directory.board_name, "MainBoard")
        self.assertEqual(by_directory.pcb_uuid, "pcb-main")
        self.assertEqual(by_directory.source_kind, "offline_eprj3")
        self.assertEqual(by_directory.completeness, "partial")
        self.assertEqual(by_directory.unit, "mil")
        self.assertEqual({net.name for net in by_directory.nets}, {"VCC"})

        pads = {pad.id: pad for pad in by_directory.pads}
        self.assertEqual(set(pads), {"pad-main-1"})
        self.assertEqual((pads["pad-main-1"].x, pads["pad-main-1"].y), (100.0, 200.0))
        self.assertEqual(pads["pad-main-1"].pad_type, "TEST")
        tracks = {track.id: track for track in by_directory.tracks}
        self.assertEqual(set(tracks), {"line-main-1"})
        self.assertEqual(tracks["line-main-1"].start, (100.0, 200.0))
        self.assertEqual(tracks["line-main-1"].end, (300.0, 200.0))

        directory_ir = normalize_raw_board(by_directory)
        manifest_ir = normalize_raw_board(by_manifest)
        self.assertEqual(directory_ir.snapshot_id, manifest_ir.snapshot_id)
        self.assertEqual(directory_ir.model_dump(), manifest_ir.model_dump())

    def test_native_manifest_preserves_layer_poly_and_region_records(self) -> None:
        raw = read_project(self.manifest, self.selector)
        records = {record["id"]: record for record in raw.opaque_records}
        prefix = "pcb/MainBoard.epcb2:"
        for line in (1, 5, 6):
            with self.subTest(line=line):
                record = records[f"{prefix}{line}"]
                self.assertEqual(record["reason"], "unrecognized_record_type")
                self.assertEqual(record["raw"], _MANIFEST_EPCB2_LINES[line - 1])
        self.assertTrue(any(
            "Preserved 3 unrecognized or partially parsed records" in warning
            for warning in raw.warnings
        ))

    def test_native_manifest_still_rejects_mismatched_selectors(self) -> None:
        for selector in (
            BoardSelector(board_name="MissingBoard"),
            BoardSelector(pcb_uuid="pcb-missing"),
            BoardSelector(pcb_uuid="pcb-main", board_name="OtherBoard"),
        ):
            with self.subTest(selector=selector), self.assertRaises(ValueError):
                read_project(self.manifest, selector)


class Eprj3ExampleProjectContractTest(unittest.TestCase):
    """The checked-in ``examples/boards/BoardA_L3`` project is a real fixture."""

    def setUp(self) -> None:
        self.project = Path(__file__).resolve().parents[2] / "examples" / "boards" / "BoardA_L3"
        self.manifest = self.project / "BoardA_L3.eprj3"
        self.selector = BoardSelector(
            pcb_uuid="643b4f08b0953315", board_name="PCB1",
        )

    def test_example_project_reads_identically_from_directory_and_manifest(self) -> None:
        by_directory = read_project(self.project, self.selector)
        by_manifest = read_project(self.manifest, self.selector)

        self.assertEqual(by_directory, by_manifest)
        self.assertEqual(by_directory.board_name, "PCB1")
        self.assertEqual(by_directory.pcb_uuid, "643b4f08b0953315")
        self.assertEqual(by_directory.unit, "mil")
        self.assertTrue(by_directory.opaque_records)
        files = next(
            record for record in by_directory.opaque_records
            if record.get("kind") == "files"
        )
        self.assertEqual(files["pcbs"], ["pcb/PCB1.epcb2"])
        selection = next(
            record for record in by_directory.opaque_records
            if record.get("kind") == "selection"
        )
        self.assertEqual(selection["file"], "pcb/PCB1.epcb2")
        self.assertTrue(any(
            record.get("kind") == "project_json" for record in by_directory.opaque_records
        ))
        self.assertEqual(
            normalize_raw_board(by_directory).snapshot_id,
            normalize_raw_board(by_manifest).snapshot_id,
        )

    def test_example_project_exposes_expected_nets_pads_and_tracks(self) -> None:
        raw = read_project(self.manifest, self.selector)

        self.assertEqual(
            {net.name for net in raw.nets},
            {"VIN_5V", "3V3_LDO", "GND", "EN_LDO", "FB_DIV"},
        )
        self.assertEqual(len(raw.pads), 10)
        self.assertEqual(len(raw.tracks), 5)


def _build_dual_manifest_project(root: Path) -> Path:
    """Create one project directory carrying two independent ``.eprj3`` manifests."""

    project = root / "DualManifest"
    pcb_dir = project / "pcb"
    pcb_dir.mkdir(parents=True)
    for stem, uuid, title in (
        ("Board", "pcb-board", "BoardTitle"),
        ("Backup", "pcb-backup", "BackupTitle"),
    ):
        (pcb_dir / f"{stem}.epcb2").write_text(
            "\n".join(_PCB_LINES) + "\n", encoding="utf-8",
        )
        manifest = {
            "name": stem,
            "format": "folder",
            "unit": "mil",
            "profile": {
                "pcbs": {
                    uuid: {
                        "uuid": uuid,
                        "title": title,
                        "path": f"pcb/{stem}.epcb2",
                    },
                },
            },
        }
        (project / f"{stem}.eprj3").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8",
        )
    return project


class Eprj3ExplicitManifestSelectionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.project = _build_dual_manifest_project(Path(self.tempdir.name))

    def test_explicit_backup_manifest_selects_its_own_pcb(self) -> None:
        board = read_project(self.project / "Board.eprj3", BoardSelector())
        backup = read_project(self.project / "Backup.eprj3", BoardSelector())

        self.assertEqual((board.board_name, board.pcb_uuid), ("BoardTitle", "pcb-board"))
        self.assertEqual((backup.board_name, backup.pcb_uuid), ("BackupTitle", "pcb-backup"))
        self.assertNotEqual(board.board_name, backup.board_name)
        self.assertNotEqual(board.pcb_uuid, backup.pcb_uuid)


class Eprj3ReaderContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.project, self.pcb = _build_eprj3(self.root)
        self.selector = BoardSelector(pcb_uuid="pcb-alpha", board_name="SyntheticBoard")

    def test_eprj3_extracts_recognized_primitives(self) -> None:
        raw = read_project(self.project, self.selector)
        self.assertEqual(raw.board_name, "SyntheticBoard")
        self.assertEqual(raw.pcb_uuid, "pcb-alpha")
        self.assertEqual(raw.source_kind, "offline_eprj3")
        self.assertEqual(raw.completeness, "partial")
        self.assertEqual(raw.unit, "mil")

        self.assertEqual({net.name for net in raw.nets}, {"GND", "VCC"})
        pads = {pad.id: pad for pad in raw.pads}
        self.assertEqual(set(pads), {"P1", "P2"})
        self.assertEqual((pads["P1"].x, pads["P1"].y), (100.0, 200.0))
        self.assertEqual(pads["P1"].net, "GND")
        self.assertEqual(pads["P1"].pad_type, "TEST")
        self.assertEqual(pads["P2"].pad_type, "unknown")
        tracks = {track.id: track for track in raw.tracks}
        self.assertEqual(set(tracks), {"T1"})
        self.assertEqual(tracks["T1"].start, (100.0, 200.0))
        self.assertEqual(tracks["T1"].end, (300.0, 200.0))
        self.assertEqual(tracks["T1"].width, 6.0)
        self.assertEqual(raw.components, ())
        self.assertEqual(raw.vias, ())

    def test_eprj3_preserves_unrecognized_and_partial_lines_verbatim(self) -> None:
        raw = read_project(self.project, self.selector)
        records = {record["id"]: record for record in raw.opaque_records}
        prefix = "pcb/synthetic.epcb:"

        unrecognized = records[f"{prefix}6"]
        self.assertEqual(unrecognized["reason"], "unrecognized_record_type")
        self.assertEqual(unrecognized["raw"], _PCB_LINES[5])

        partial = records[f"{prefix}7"]
        self.assertEqual(partial["reason"], "invalid_pad_geometry")
        self.assertEqual(partial["raw"], _PCB_LINES[6])

        non_json = records[f"{prefix}8"]
        self.assertEqual(non_json["reason"], "non_json_line")
        self.assertEqual(non_json["raw"], _PCB_LINES[7])

        self.assertTrue(any(
            "Preserved 3 unrecognized or partially parsed records"
            in warning for warning in raw.warnings
        ))

    def test_eprj3_read_is_deterministic(self) -> None:
        first = read_project(self.project, self.selector)
        second = Eprj3Reader().read(self.project, self.selector)
        self.assertEqual(first, second)
        first_ir = normalize_raw_board(first)
        second_ir = normalize_raw_board(second)
        self.assertEqual(first_ir.snapshot_id, second_ir.snapshot_id)
        self.assertEqual(first_ir.model_dump(), second_ir.model_dump())
        self.assertEqual(first_ir.completeness, "partial")
        self.assertEqual(first_ir.source_kind, "offline_eprj3")

    def test_eprj3_selector_mismatch_and_invalid_paths_are_rejected(self) -> None:
        for selector in (
            BoardSelector(board_name="MissingBoard"),
            BoardSelector(pcb_uuid="pcb-missing"),
            BoardSelector(pcb_uuid="pcb-alpha", board_name="SecondBoard"),
        ):
            with self.subTest(selector=selector), self.assertRaises(ValueError):
                read_project(self.project, selector)

        with self.assertRaises(FileNotFoundError):
            read_project(self.root / "Missing.eprj3", BoardSelector())

        link = self.root / "Linked.eprj3"
        with _simulated_symlink_entry(link), self.assertRaises(ValueError):
            read_project(link, self.selector)

        regular_file = self.root / "Regular.eprj3"
        regular_file.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            read_project(regular_file, BoardSelector())

    def test_eprj3_manifest_unit_takes_precedence_over_single_conflicting_record_unit(self) -> None:
        mm_root = self.root / "mm_project"
        project, pcb = _build_eprj3(mm_root)
        manifest_path = project / "project.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["unit"] = "mm"
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        lines = [
            '{"type":"NET","name":"GND","pad_ids":["P1"]}',
            '{"type":"PAD","id":"P1","layer":"TopLayer","x":10,"y":20,"width":2,"height":2,"net":"GND","unit":"mil"}',
        ]
        pcb.write_text("\n".join(lines) + "\n", encoding="utf-8")

        raw = read_project(project, BoardSelector(pcb_uuid="pcb-alpha", board_name="SyntheticBoard"))
        self.assertEqual(raw.unit, "mm")
        self.assertTrue(any("conflicting coordinate units" in warning for warning in raw.warnings))

    def test_eprj2_rejects_symlink_or_reparse_in_ancestor_directory(self) -> None:
        ancestor = self.root / "linked_parent"
        ancestor.mkdir()
        db = _build_eprj2(ancestor)
        selector = BoardSelector(pcb_uuid="pcb-alpha", board_name="SyntheticBoard")
        with _simulated_symlink_entry(ancestor.absolute()), self.assertRaises(ValueError):
            read_project(db, selector)


if __name__ == "__main__":
    unittest.main()
