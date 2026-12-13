"""Reuse the production CI turn driver while changing the exposed interface."""
from dataclasses import replace
import json

from socialrsi.capabilities.state_ledger import StateLedger
from socialrsi.phase14.driver import Phase14TurnDriver, _SemaphoreDockerExecutor
from socialrsi.phase16.config import CONDITIONS
from socialrsi.phase16.sandbox import LibraryExecutor, Phase16DockerExecutor, Phase16Workspace


class VisibleLedger(StateLedger):
    """An explicit addressed record never expands what the evaluated seat may see."""
    def sync_turn(self, *, raw_channel_messages=None, **kwargs):
        if raw_channel_messages is not None:
            seat = self.evaluated_seat.casefold()

            def visible(m):
                if str(m.get("seat") or "").casefold() == seat:
                    return True
                recipients = m.get("recipients")
                private = str(m.get("visibility_scope") or m.get("visibility") or "").lower() == "private"
                if recipients is None:
                    return not private
                if not isinstance(recipients, (tuple, list)):
                    return False
                return seat in {str(x).casefold() for x in recipients}

            raw_channel_messages = [m for m in raw_channel_messages if visible(m)]
        return super().sync_turn(raw_channel_messages=raw_channel_messages, **kwargs)


class Phase16Driver(Phase14TurnDriver):
    def __init__(self, *, arm, role_name, all_seats=None,
                 docker_semaphore=None, library_image=None, sandbox_executor=None, **kwargs):
        self.condition = CONDITIONS[arm]
        super().__init__(arm=arm, role_name=role_name, all_seats=all_seats,
                         spec_override=self.condition.spec(), docker_semaphore=docker_semaphore,
                         ledger=VisibleLedger(evaluated_seat=role_name, all_seats=all_seats), **kwargs)
        old = self.workspace
        workspace_arm = "B_notes"
        executor = None
        if self.condition.python:
            if self.condition.library and library_image is None and sandbox_executor is None:
                raise ValueError("Phase 16 library arms require the verified library image")
            workspace_arm = "D_exec_persist" if self.condition.persist else "C_exec_turn"
            budget = replace(old.budget, docker_image=library_image or old.budget.docker_image)
            docker = sandbox_executor or _SemaphoreDockerExecutor(Phase16DockerExecutor(budget), docker_semaphore)
            executor = LibraryExecutor(docker, self, with_library=self.condition.library)
        self.workspace = Phase16Workspace(arm=workspace_arm, episode_id=old.episode_id,
                                          role_name=old.role_name, budget=old.budget, executor=executor)
        self.workspace.easy_library = self.condition.easy_library

    def _workspace_prompt_suffix(self) -> str:
        if not self.condition.dynamic_inventory:
            return ""
        # Use metadata without calling workspace_list or consuming/counting a model tool call.
        # Keep this separate from the social ledger so filenames cannot create protocol facts.
        entries = [
            {"path": path, "bytes": meta["bytes"], "written_round": meta["written_round"]}
            for path, meta in self.workspace.snapshot_hashes().items()
        ]
        shown = []
        for entry in entries:
            if len(json.dumps(shown + [entry], ensure_ascii=False)) > 5000:
                break
            shown.append(entry)
        data = {"files": shown, "omitted": len(entries) - len(shown)}
        return ("[PRIVATE WORKSPACE INVENTORY — metadata only, not social evidence]\n"
                + json.dumps(data, ensure_ascii=False)
                + "\nInspect or update these private files only when useful.")
