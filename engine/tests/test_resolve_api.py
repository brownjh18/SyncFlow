"""Tests for the Resolve handoff that do not need a running Resolve."""

from __future__ import annotations

from pathlib import Path

import pytest

from syncflow.export import resolve_api


class FakeTimeline:
    def __init__(self, name: str) -> None:
        self.name = name

    def GetName(self) -> str:
        return self.name


class FakeMediaPool:
    def __init__(self, project: "FakeProject", *, fail_first: bool = False, none_first: bool = False):
        self.project = project
        self.imports: list[tuple[str, dict | None]] = []
        self.fail_first = fail_first
        self.none_first = none_first
        self.calls = 0

    def ImportTimelineFromFile(self, path: str, options: dict | None = None):
        self.calls += 1
        self.imports.append((path, options))
        if self.fail_first and self.calls == 1:
            raise RuntimeError("boom")
        if self.none_first and self.calls == 1:
            return None
        timeline = FakeTimeline((options or {}).get("timelineName", "imported"))
        self.project.timelines.append(timeline)
        return timeline


class FakeProject:
    def __init__(self, name: str, timelines: list[FakeTimeline] | None = None) -> None:
        self.name = name
        self.timelines = list(timelines or [])
        self.media_pool: FakeMediaPool | None = None

    def GetName(self) -> str:
        return self.name

    def SetName(self, name: str) -> bool:
        self.name = name
        return True

    def GetTimelineCount(self) -> int:
        return len(self.timelines)

    def GetTimelineByIndex(self, index: int):
        if 1 <= index <= len(self.timelines):
            return self.timelines[index - 1]
        return None

    def GetMediaPool(self):
        return self.media_pool


class FakeProjectManager:
    def __init__(self, project: FakeProject | None) -> None:
        self.project = project
        self.imports: list[tuple[str, dict]] = []
        self.closed: list[str] = []
        self.created: list[str] = []
        self.saves = 0

    def GetCurrentProject(self):
        return self.project

    def GetProjectListInCurrentFolder(self):
        return [self.project.name] if self.project else []

    def SaveProject(self) -> bool:
        self.saves += 1
        return True

    def CloseProject(self, project) -> bool:
        self.closed.append(project.GetName())
        self.project = None
        return True

    def CreateProject(self, name: str):
        self.project = FakeProject(name)
        self.created.append(name)
        return self.project

    def ImportTimelineFromFile(self, path: str, options: dict):
        timeline = FakeTimeline(options.get("timelineName", "imported"))
        assert self.project is not None
        self.project.timelines.append(timeline)
        self.imports.append((path, options))
        return timeline


class FakeResolve:
    def __init__(self, project_manager: FakeProjectManager) -> None:
        self.project_manager = project_manager

    def GetProjectManager(self):
        return self.project_manager


@pytest.fixture()
def fcpxml(tmp_path: Path) -> Path:
    path = tmp_path / "demo.fcpxml"
    path.write_text("<fcpxml/>", encoding="utf-8")
    return path


def _install(monkeypatch, project_manager: FakeProjectManager) -> None:
    monkeypatch.setattr(
        resolve_api, "ensure_running", lambda **_: FakeResolve(project_manager)
    )


def test_unique_timeline_name_uses_base_when_free():
    project = FakeProject("Edit", [FakeTimeline("Intro")])
    assert resolve_api._unique_timeline_name(project, "Take 2", "fallback") == "Take 2"


def test_unique_timeline_name_suffixes_a_collision():
    project = FakeProject("Edit", [FakeTimeline("Take 2")])
    name = resolve_api._unique_timeline_name(project, "Take 2", "fallback")
    assert name != "Take 2"
    assert name.startswith("Take 2 ")


def test_new_project_mode_saves_closes_and_imports(monkeypatch, fcpxml):
    old = FakeProject("Old Work")
    manager = FakeProjectManager(old)
    _install(monkeypatch, manager)

    name = resolve_api.import_fcpxml(
        fcpxml, "Take 1", project_name="Take 1", launch=False
    )

    assert name == "Take 1"
    assert manager.closed == ["Old Work"]
    assert manager.project is not None
    assert manager.project.GetName() == "Take 1"
    assert manager.created == ["Take 1"]
    assert len(manager.imports) == 1
    assert manager.saves >= 2


def test_same_project_mode_keeps_project_and_adds_timeline(monkeypatch, fcpxml):
    project = FakeProject("Edit", [FakeTimeline("Take 1")])
    manager = FakeProjectManager(project)
    _install(monkeypatch, manager)

    name = resolve_api.import_fcpxml(
        fcpxml, "Take 1", project_name="Ignored", same_project=True, launch=False
    )

    assert name != "Take 1"
    assert manager.closed == []
    assert manager.created == []
    assert manager.project is project
    assert [timeline.GetName() for timeline in project.timelines] == ["Take 1", name]
    assert manager.saves == 1


def test_same_project_names_an_untitled_project(monkeypatch, fcpxml):
    project = FakeProject("Untitled Project")
    manager = FakeProjectManager(project)
    _install(monkeypatch, manager)

    resolve_api.import_fcpxml(
        fcpxml, "Morning", project_name="Morning", same_project=True, launch=False
    )

    assert manager.project is project
    assert project.GetName() == "Morning"
    assert manager.closed == []
    assert manager.created == []


class FakeProjectManagerNoImport:
    # Resolve 21.1.2 exposes ImportTimelineFromFile on MediaPool, not ProjectManager.
    def __init__(self, project: FakeProject | None) -> None:
        self.project = project
        self.closed: list[str] = []
        self.created: list[str] = []
        self.saves = 0

    def GetCurrentProject(self):
        return self.project

    def GetProjectListInCurrentFolder(self):
        return [self.project.name] if self.project else []

    def SaveProject(self) -> bool:
        self.saves += 1
        return True

    def CloseProject(self, project) -> bool:
        self.closed.append(project.GetName())
        self.project = None
        return True

    def CreateProject(self, name: str):
        self.project = FakeProject(name)
        self.created.append(name)
        return self.project


def test_import_prefers_media_pool_when_project_manager_lacks_method(monkeypatch, fcpxml):
    project = FakeProject("Edit")
    project.media_pool = FakeMediaPool(project)
    manager = FakeProjectManagerNoImport(project)
    _install(monkeypatch, manager)

    name = resolve_api.import_fcpxml(fcpxml, "Take 1", same_project=True, launch=False)

    assert name == "Take 1"
    assert project.media_pool.imports == [(str(fcpxml), {"timelineName": "Take 1"})]


def test_import_retries_when_media_pool_returns_none(monkeypatch, fcpxml):
    project = FakeProject("Edit")
    project.media_pool = FakeMediaPool(project, none_first=True)
    manager = FakeProjectManagerNoImport(project)
    _install(monkeypatch, manager)

    name = resolve_api.import_fcpxml(fcpxml, "Take 2", same_project=True, launch=False)

    assert name == "Take 2"
    assert project.media_pool.calls == 2


def test_import_surfaces_media_pool_error(monkeypatch, fcpxml):
    project = FakeProject("Edit")
    project.media_pool = FakeMediaPool(project)
    manager = FakeProjectManagerNoImport(project)
    _install(monkeypatch, manager)

    def always_fail(path: str, options: dict | None = None):
        raise RuntimeError("media pool refused")

    project.media_pool.ImportTimelineFromFile = always_fail  # type: ignore[assignment]

    with pytest.raises(RuntimeError) as exc:
        resolve_api.import_fcpxml(fcpxml, "Take 3", same_project=True, launch=False)

    message = str(exc.value)
    assert "media pool refused" in message
    # The real MediaPool failure must be visible (old code hid it behind the
    # ProjectManager "does not expose" message).
    assert "MediaPool.ImportTimelineFromFile" in message
