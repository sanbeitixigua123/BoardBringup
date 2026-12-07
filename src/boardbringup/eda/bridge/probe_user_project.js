return (async () => {
    const project = await eda.dmt_Project.getCurrentProjectInfo();
    if (project === null || typeof project !== "object" || Array.isArray(project)) {
        return null;
    }
    return {
        uuid: typeof project.uuid === "string" ? project.uuid : null,
        friendlyName: typeof project.friendlyName === "string" ? project.friendlyName : null,
        name: typeof project.name === "string" ? project.name : null,
        teamUuid: typeof project.teamUuid === "string" ? project.teamUuid : null,
    };
})();
