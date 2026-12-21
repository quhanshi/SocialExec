"""Offline image pin and isolation checks. No real Docker or guest code."""
import json
import subprocess

import pytest

from socialrsi.workspace import shell_backend as shell


IMAGE = "sha256:" + "1" * 64
OTHER = "sha256:" + "2" * 64


def test_explicit_content_id_needs_no_tag_lookup(monkeypatch):
    def unwanted(*args, **kwargs):
        pytest.fail("unexpected lookup of a frozen image")

    monkeypatch.setattr(shell, "_capture", unwanted)
    assert shell.ShellBackend(image=IMAGE)._local_image_id() == IMAGE


def test_local_image_pin_is_per_backend_and_a_failed_lookup_can_retry(monkeypatch):
    answers = iter(("not-an-id", IMAGE, OTHER))

    def capture(args, **kwargs):
        assert args[:3] == ["docker", "image", "inspect"]
        return shell._Captured(0, next(answers).encode(), b"", False)

    monkeypatch.setattr(shell, "_capture", capture)
    backend = shell.ShellBackend()
    with pytest.raises(shell.DockerSandboxUnavailableError):
        backend._local_image_id()
    assert backend._local_image_id() == backend._local_image_id() == IMAGE
    assert shell.ShellBackend()._local_image_id() == OTHER


@pytest.mark.parametrize("second_image", [None, OTHER, IMAGE])
def test_pinned_image_still_checks_fresh_container_before_injection(monkeypatch, second_image):
    calls = []
    injected = []
    images = iter((IMAGE, second_image))

    def docker(args, **kwargs):
        calls.append(args)
        if args[1] == "run":
            assert "--pull=never" in args and args[-3:] == [IMAGE, "sleep", "infinity"]
            return subprocess.CompletedProcess(args, 0, "container-id", "")
        if args[1] == "inspect":
            info = {
                "Image": next(images),
                "Config": {"User": "1000:1000", "Image": IMAGE},
                "HostConfig": {"NetworkMode": "none", "ReadonlyRootfs": True, "CapDrop": ["ALL"],
                               "SecurityOpt": ["no-new-privileges:true"]},
            }
            return subprocess.CompletedProcess(args, 0, json.dumps([info]), "")
        assert args[1] in ("rm", "ps")
        return subprocess.CompletedProcess(args, 0, "", "")

    def stop_before_command(sandbox, *args, **kwargs):
        injected.append(sandbox.container_name)
        raise shell.DockerSandboxUnavailableError("simulated injection failure")

    monkeypatch.setattr(subprocess, "run", docker)
    monkeypatch.setattr(shell, "_capture", lambda *a, **k: shell._Captured(0, IMAGE.encode(), b"", False))
    monkeypatch.setattr(shell, "inject_raw_tar", stop_before_command)
    backend = shell.ShellBackend()
    before = {"note.md": b"unchanged"}
    for _ in range(2):
        result, after = backend.run("true", before, {}, {})
        assert result.sandbox_error and after == before
    assert [a[1] for a in calls] == ["run", "inspect", "rm", "ps"] * 2
    names = [a[a.index("--name") + 1] for a in calls if a[1] == "run"]
    assert names[0] != names[1]
    assert injected == (names if second_image == IMAGE else names[:1])
