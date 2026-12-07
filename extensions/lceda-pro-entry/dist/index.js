var edaEsbuildExportName = (function () {
  "use strict";

  function activate() {
    return true;
  }

  function cleanProject(value) {
    if (typeof value !== "string") return null;
    var name = value.replace(/[\p{Cc}\p{Cf}]/gu, "").replace(/[\/\\]/g, "").replace(/\.\./g, "").trim();
    name = Array.from(name).slice(0, 120).join("");
    return name || null;
  }

  function cleanUuid(value) {
    return typeof value === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(value) ? value : null;
  }

  async function openGuide() {
    try {
      await eda.sys_IFrame.openIFrame("/iframe/guide.html", 760, 640);
      return true;
    } catch (error) {
      try {
        await eda.sys_Message.showToastMessage("无法打开离线指引，请运行 安装EDA插件.bat 或 启动BoardBringup.bat。");
      } catch (_) {
        // Ignore toast delivery errors when both UI surfaces are unavailable.
      }
      return false;
    }
  }

  async function launch(action) {
    try {
      var project = null;
      var uuid = null;
      try {
        var info = await eda.dmt_Project.getCurrentProjectInfo();
        if (info && typeof info === "object") {
          project = cleanProject(info.friendlyName) || cleanProject(info.name);
          uuid = cleanUuid(info.uuid);
        }
      } catch (error) {
        await eda.sys_Message.showToastMessage("当前工程信息不可用，将打开工作台后选择工程。");
      }
      var uri = "boardbringup://launch?v=1&action=" + action;
      if (project) uri += "&project=" + encodeURIComponent(project);
      if (uuid) uri += "&uuid=" + encodeURIComponent(uuid);
      var opened = await eda.sys_Window.open(uri, "_blank");
      if (opened === false) throw new Error("Protocol launch rejected");
      await eda.sys_Message.showToastMessage("已请求打开 BoardBringup；未响应时请查看安装与使用指引。");
      return true;
    } catch (error) {
      await eda.sys_Message.showToastMessage("BoardBringup 唤起失败，正在打开离线安装指引。");
      return openGuide();
    }
  }

  function openStudio() { return launch("open"); }
  function openDft() { return launch("dft"); }
  function openWorkbench() { return launch("workbench"); }
  function about() {
    return eda.sys_Message.showToastMessage("BoardBringup 1.5.0 · 低压直流板卡 DFT 与回板排障入口 · MIT");
  }

  return { activate: activate, openStudio: openStudio, openDft: openDft, openWorkbench: openWorkbench, openGuide: openGuide, about: about };
})();
