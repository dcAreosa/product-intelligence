"""Automated portability, safety, retention & packaging tests for deploy/ops/pip-ops.sh."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_OPS_DIR = REPO_ROOT / "deploy" / "ops"
PIP_OPS_SH = DEPLOY_OPS_DIR / "pip-ops.sh"


def _run_ops(
    script: Path,
    args: list[str],
    *,
    env_override: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("PIP_OPS_DIR", None)
    env.pop("PIP_OPS_ENV_FILE", None)
    if env_override:
        env.update(env_override)
    return subprocess.run(
        ["bash", str(script), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _setup_isolated_runtime(
    tmp_path: Path,
    *,
    extra_env: dict[str, str] | None = None,
    env_mode: int = 0o600,
    secrets_mode: int = 0o700,
    state_mode: int = 0o700,
    backups_mode: int = 0o700,
) -> tuple[Path, Path]:
    """Copy deploy/ops outside Git and create a minimal synthetic runtime dir."""
    deploy_dir = tmp_path / "standalone_deploy"
    deploy_dir.mkdir(parents=True, exist_ok=True)
    for name in (
        "docker-compose.ops.yml",
        "docker-compose.shared-oidc.yml",
        "nginx.ops.conf.template",
        "nginx.shared-oidc.conf.template",
        "pip-ops.sh",
        ".env.ops.example",
        "INSTALL.md",
    ):
        shutil.copy2(DEPLOY_OPS_DIR / name, deploy_dir / name)

    runtime_dir = tmp_path / "runtime"
    secrets_dir = runtime_dir / "secrets"
    state_dir = runtime_dir / "state"
    backups_dir = runtime_dir / "backups"
    for d, mode in (
        (runtime_dir, 0o700),
        (secrets_dir, secrets_mode),
        (state_dir, state_mode),
        (backups_dir, backups_mode),
    ):
        d.mkdir(parents=True, exist_ok=True)
        d.chmod(mode)

    uid = os.getuid()
    gid = os.getgid()
    values: dict[str, str] = {
        "PIP_DEPLOYMENT_PROFILE": "synthetic_local",
        "COMPOSE_PROJECT_NAME": "pip-unit-test-isolated",
        "PIP_IMAGE_TAG": "rev-7bdfe2e",
        "POSTGRES_DB": "pip_unit_test",
        "POSTGRES_USER": "pi_unit_test",
        "POSTGRES_PASSWORD": "unit_secret_pw_never_print_me",
        "OPS_PROXY_BEARER_TOKEN": "unit_bearer_secret_never_print_me",
        "API_AUTH_TOKENS_JSON": (
            '\'[{"token":"unit_bearer_secret_never_print_me","principal_id":"unit-op",'
            '"role":"scoped_analyst","allowed_source_codes":["demo"],"allow_all_scopes":false,'
            '"read_only":true,"can_trigger_sync":false}]\''
        ),
        "FRONTEND_BIND_HOST": "127.0.0.1",
        "FRONTEND_PORT": "5199",
        "FRONTEND_SERVER_NAMES": '"127.0.0.1 localhost"',
        "BACKEND_BIND_HOST": "127.0.0.1",
        "BACKEND_PORT": "8099",
        "OPS_UID": str(uid),
        "OPS_GID": str(gid),
        "OPS_SECRETS_DIR": str(secrets_dir),
        "OPS_STATE_DIR": str(state_dir),
        "OPS_BACKUPS_DIR": str(backups_dir),
    }
    if extra_env:
        values.update(extra_env)

    env_file = runtime_dir / ".env"
    env_file.write_text(
        "\n".join(f"{k}={v}" for k, v in values.items()) + "\n",
        encoding="utf-8",
    )
    env_file.chmod(env_mode)
    return deploy_dir / "pip-ops.sh", env_file


def _has_local_rev_images(tag: str = "rev-7bdfe2e") -> bool:
    for repo in ("pip-backend", "pip-frontend"):
        res = subprocess.run(
            ["docker", "image", "inspect", f"{repo}:{tag}"],
            capture_output=True,
            check=False,
        )
        if res.returncode != 0:
            return False
    return True


def test_missing_env_file_fails_closed_without_personal_default(tmp_path: Path) -> None:
    script, _ = _setup_isolated_runtime(tmp_path)
    res = _run_ops(script, ["validate"])
    assert res.returncode != 0
    assert "Operational .env path is required" in res.stderr
    assert not re.search(r"/home/[A-Za-z0-9._-]+", res.stderr)
    assert str(Path.home()) not in res.stderr


def test_profile_and_network_safety_rejects_non_loopback_and_shared_oidc(tmp_path: Path) -> None:
    # 1. Non-loopback bind host rejected under trusted_loopback
    script, env_file = _setup_isolated_runtime(
        tmp_path / "case1",
        extra_env={
            "PIP_DEPLOYMENT_PROFILE": "trusted_loopback",
            "FRONTEND_BIND_HOST": "0.0.0.0",
        },
    )
    res = _run_ops(script, ["--env-file", str(env_file), "validate"])
    assert res.returncode != 0
    assert "forbids non-loopback FRONTEND_BIND_HOST" in res.stderr
    assert "unit_secret_pw_never_print_me" not in (res.stdout + res.stderr)
    assert "unit_bearer_secret_never_print_me" not in (res.stdout + res.stderr)

    # 2. Non-loopback server_name rejected under trusted_loopback
    script2, env_file2 = _setup_isolated_runtime(
        tmp_path / "case2",
        extra_env={
            "PIP_DEPLOYMENT_PROFILE": "trusted_loopback",
            "FRONTEND_SERVER_NAMES": '"pip.zoca.internal"',
        },
    )
    res2 = _run_ops(script2, ["--env-file", str(env_file2), "validate"])
    assert res2.returncode != 0
    assert "forbids non-loopback FRONTEND_SERVER_NAMES" in res2.stderr

    # 3. shared_oidc profile fails closed when missing OIDC config or with static Bearer tokens
    script3, env_file3 = _setup_isolated_runtime(
        tmp_path / "case3",
        extra_env={"PIP_DEPLOYMENT_PROFILE": "shared_oidc"},
    )
    res3 = _run_ops(script3, ["--env-file", str(env_file3), "validate"])
    assert res3.returncode != 0
    assert "shared_oidc" in res3.stderr
    assert "OPS_PROXY_BEARER_TOKEN" in res3.stderr


def test_shared_oidc_profile_validation_and_compose_hardening(tmp_path: Path) -> None:
    """Verify shared_oidc rejects unsafe/contradictory config and passes when properly hardened."""
    valid_shared_env = {
        "PIP_DEPLOYMENT_PROFILE": "shared_oidc",
        "AUTH_MODE": "oidc_session",
        "OPS_PROXY_BEARER_TOKEN": "",
        "API_AUTH_TOKENS_JSON": "",
        "FRONTEND_BIND_HOST": "127.0.0.1",
        "FRONTEND_SERVER_NAMES": '"pip.example.com"',
        "OIDC_PROVIDER_KIND": "entra",
        "OIDC_TENANT_ID": "11111111-1111-1111-1111-111111111111",
        "OIDC_ISSUER_URL": "https://login.microsoftonline.com/11111111-1111-1111-1111-111111111111/v2.0",
        "OIDC_CLIENT_ID": "pip-client-id",
        "OIDC_CLIENT_SECRET": "oidc_client_secret_never_print_me",
        "OIDC_REDIRECT_URI": "https://pip.example.com/api/v1/auth/callback",
        "OIDC_COOKIE_SECURE": "true",
        "OIDC_ACCESS_ASSIGNMENTS_JSON": (
            '\'[{"subject":"entra:11111111-1111-1111-1111-111111111111:22222222-2222-2222-2222-222222222222",'
            '"access_level":"analyst","allowed_source_codes":["zoca_woocommerce"],'
            '"allowed_gsc_properties":[],"allowed_ga4_properties":[],"allowed_ads_accounts":[]}]\''
        ),
        "SYNC_TRIGGER_ALLOWED_ORIGINS": "https://pip.example.com",
        "SYNC_TRIGGER_ALLOWED_HOSTS": "pip.example.com",
    }

    # 1. Valid shared_oidc passes config/network/profile validation
    script_ok, env_ok = _setup_isolated_runtime(tmp_path / "ok", extra_env=valid_shared_env)
    res_ok = _run_ops(script_ok, ["--env-file", str(env_ok), "validate"])
    if _has_local_rev_images():
        assert res_ok.returncode == 0, res_ok.stderr
    else:
        assert "Validation FAILED with 2 error(s)." in res_ok.stderr, res_ok.stderr
        assert "Backend image not available locally:" in res_ok.stderr
        assert "Frontend image not available locally:" in res_ok.stderr
    assert "oidc_client_secret_never_print_me" not in (res_ok.stdout + res_ok.stderr)

    # 2. Rendered Compose config for shared_oidc has NO backend host ports & uses shared Nginx
    compose_out = subprocess.run(
        [
            "docker",
            "compose",
            "--project-name",
            "pip-shared-oidc-render-test",
            "--env-file",
            str(env_ok),
            "-f",
            str(script_ok.parent / "docker-compose.ops.yml"),
            "-f",
            str(script_ok.parent / "docker-compose.shared-oidc.yml"),
            "config",
            "--format",
            "json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    rendered = json.loads(compose_out.stdout)
    assert rendered["services"]["backend"].get("ports", []) == []
    assert rendered["services"]["postgres"].get("ports", []) == []
    assert rendered["services"]["backend"]["environment"]["AUTH_MODE"] == "oidc_session"
    assert rendered["services"]["backend"]["environment"]["OIDC_COOKIE_SECURE"] == "true"
    assert rendered["services"]["backend"]["environment"]["API_AUTH_TOKENS_JSON"] == ""
    assert rendered["services"]["frontend"]["environment"]["OPS_PROXY_BEARER_TOKEN"] == ""
    fe_mounts = rendered["services"]["frontend"]["volumes"]
    assert any("nginx.shared-oidc.conf.template" in str(m.get("source", "")) for m in fe_mounts)

    # 3. Contradictory/unsafe variants fail closed
    for label, override, expected_err in [
        ("http_origin", {"SYNC_TRIGGER_ALLOWED_ORIGINS": "http://pip.example.com"}, "https://"),
        (
            "http_redirect",
            {"OIDC_REDIRECT_URI": "http://pip.example.com/api/v1/auth/callback"},
            "https://",
        ),
        ("insecure_cookie", {"OIDC_COOKIE_SECURE": "false"}, "OIDC_COOKIE_SECURE"),
        (
            "insecure_http_flag",
            {"OIDC_ALLOW_INSECURE_HTTP_FOR_TESTS": "true"},
            "OIDC_ALLOW_INSECURE_HTTP_FOR_TESTS",
        ),
        ("bearer_token_set", {"OPS_PROXY_BEARER_TOKEN": "some-token"}, "OPS_PROXY_BEARER_TOKEN"),
        ("static_tokens_set", {"API_AUTH_TOKENS_JSON": "[{}]"}, "API_AUTH_TOKENS_JSON"),
        ("wrong_auth_mode", {"AUTH_MODE": "token"}, "AUTH_MODE=oidc_session"),
        ("non_loopback_fe", {"FRONTEND_BIND_HOST": "0.0.0.0"}, "FRONTEND_BIND_HOST"),
        ("missing_tenant_entra", {"OIDC_TENANT_ID": ""}, "OIDC_TENANT_ID"),
    ]:
        bad_env = {**valid_shared_env, **override}
        sc, ef = _setup_isolated_runtime(tmp_path / f"bad_{label}", extra_env=bad_env)
        res = _run_ops(sc, ["--env-file", str(ef), "validate"])
        assert res.returncode != 0, f"Expected failure for {label}"
        assert expected_err in res.stderr, f"{label}: expected {expected_err!r} in {res.stderr!r}"

    # 4. Direct 'up' startup rejects unsafe shared_oidc without invoking standalone 'validate'
    sc_up, ef_up = _setup_isolated_runtime(
        tmp_path / "bad_up_direct",
        extra_env={
            **valid_shared_env,
            "OIDC_REDIRECT_URI": "http://pip.example.com/api/v1/auth/callback",
        },
    )
    res_up = _run_ops(sc_up, ["--env-file", str(ef_up), "up"])
    assert res_up.returncode != 0
    assert "https://" in res_up.stderr


def test_validate_rejects_placeholders_unsafe_perms_and_uid_mismatch(tmp_path: Path) -> None:
    # Placeholder password
    script1, env_file1 = _setup_isolated_runtime(
        tmp_path / "placeholder",
        extra_env={"POSTGRES_PASSWORD": "REPLACE_WITH_STRONG_RANDOM_PASSWORD"},
    )
    res1 = _run_ops(script1, ["--env-file", str(env_file1), "validate"])
    assert res1.returncode != 0
    assert "unresolved placeholder" in res1.stderr

    # Unsafe .env permissions (644) and secrets dir permissions (755)
    script2, env_file2 = _setup_isolated_runtime(
        tmp_path / "perms",
        env_mode=0o644,
        secrets_mode=0o755,
    )
    res2 = _run_ops(script2, ["--env-file", str(env_file2), "validate"])
    assert res2.returncode != 0
    assert "unsafe permissions (644)" in res2.stderr
    assert "unsafe permissions (755)" in res2.stderr

    # UID mismatch on OPS_STATE_DIR
    script3, env_file3 = _setup_isolated_runtime(
        tmp_path / "uid",
        extra_env={"OPS_UID": "65534"},
    )
    res3 = _run_ops(script3, ["--env-file", str(env_file3), "validate"])
    assert res3.returncode != 0
    assert "OPS_STATE_DIR" in res3.stderr
    assert "65534" in res3.stderr

    # Missing configured credential file
    script4, env_file4 = _setup_isolated_runtime(
        tmp_path / "missing_cred",
        extra_env={"GA4_CREDENTIALS_PATH": "/run/pip-secrets/missing-ga4.json"},
    )
    res4 = _run_ops(script4, ["--env-file", str(env_file4), "validate"])
    assert res4.returncode != 0
    assert "GA4_CREDENTIALS_PATH" in res4.stderr


@pytest.mark.skipif(not _has_local_rev_images(), reason="Local rev-7bdfe2e images not present")
def test_standalone_validate_passes_outside_git_without_real_credentials(tmp_path: Path) -> None:
    script, env_file = _setup_isolated_runtime(tmp_path)
    res = _run_ops(script, ["--env-file", str(env_file), "validate"])
    assert res.returncode == 0, res.stderr
    assert "Validation PASSED (0 errors)." in res.stdout
    assert "unit_secret_pw_never_print_me" not in (res.stdout + res.stderr)
    assert "unit_bearer_secret_never_print_me" not in (res.stdout + res.stderr)


def test_retention_preserves_protected_and_ignores_corrupt_dumps(tmp_path: Path) -> None:
    script, env_file = _setup_isolated_runtime(tmp_path)
    bdir = tmp_path / "runtime" / "backups"

    def _write_dump(name: str, content: bytes, *, bad_sha: bool = False) -> None:
        p = bdir / name
        p.write_bytes(content)
        p.chmod(0o600)
        digest = hashlib.sha256(content).hexdigest()
        if bad_sha:
            digest = "0" * 64
        (bdir / f"{name}.sha256").write_text(f"{digest}  {name}\n", encoding="utf-8")

    # Protected dumps (must NEVER be pruned)
    _write_dump("pip_ops_pre_upgrade_rev-1.dump", b"pre-data")
    _write_dump("pip_ops_post_3c2_rev-2.dump", b"post-data")
    _write_dump("pip_ops_sanitized_rev-3.dump", b"sanitized-data")
    # Invalid routine dumps (must NOT count toward keep-daily)
    _write_dump("pip_ops_20261205T010000Z.dump", b"")  # empty
    _write_dump("pip_ops_20261204T010000Z.dump", b"corrupt", bad_sha=True)
    # 3 valid routine dumps
    _write_dump("pip_ops_20261203T010000Z.dump", b"day3")
    _write_dump("pip_ops_20261202T010000Z.dump", b"day2")
    _write_dump("pip_ops_20261201T010000Z.dump", b"day1")

    # Dry-run with --keep-daily 2
    dry = _run_ops(script, ["--env-file", str(env_file), "retention", "--keep-daily", "2"])
    assert dry.returncode == 0, dry.stderr
    assert "Protected dumps:    3" in dry.stdout
    assert "Valid routine:      3" in dry.stdout
    assert "Invalid/incomplete: 2" in dry.stdout
    assert "WOULD PRUNE: pip_ops_20261201T010000Z.dump" in dry.stdout
    assert (bdir / "pip_ops_20261201T010000Z.dump").exists()

    # Apply with --keep-daily 2
    applied = _run_ops(
        script,
        ["--env-file", str(env_file), "retention", "--keep-daily", "2", "--apply"],
    )
    assert applied.returncode == 0, applied.stderr
    assert not (bdir / "pip_ops_20261201T010000Z.dump").exists()
    assert not (bdir / "pip_ops_20261201T010000Z.dump.sha256").exists()
    # Latest 2 valid routine + all 3 protected remain intact
    for kept in (
        "pip_ops_20261203T010000Z.dump",
        "pip_ops_20261202T010000Z.dump",
        "pip_ops_pre_upgrade_rev-1.dump",
        "pip_ops_post_3c2_rev-2.dump",
        "pip_ops_sanitized_rev-3.dump",
    ):
        assert (bdir / kept).exists()


@pytest.mark.skipif(not _has_local_rev_images(), reason="Local rev-7bdfe2e images not present")
def test_package_release_manifest_and_exclusions(tmp_path: Path) -> None:
    out_dir = tmp_path / "releases"
    # Verify env example has zero real credentials or personal paths.
    example_text = (DEPLOY_OPS_DIR / ".env.ops.example").read_text(encoding="utf-8")
    assert not re.search(r"/home/[A-Za-z0-9._-]+", example_text)
    assert str(Path.home()) not in example_text
    assert "zoca-ops-local" not in example_text
    assert 'can_trigger_sync":false' in example_text
    assert "PIP_DEPLOYMENT_PROFILE=trusted_loopback" in example_text

    # Verify deploy/ops/pip-ops.sh has no hardcoded personal home path
    script_text = PIP_OPS_SH.read_text(encoding="utf-8")
    assert not re.search(r"/home/[A-Za-z0-9._-]+", script_text)
    assert str(Path.home()) not in script_text

    # Confirm package-release requires git checkout when invoked from standalone dir
    standalone_script, _ = _setup_isolated_runtime(tmp_path / "standalone_pkg")
    no_git = _run_ops(
        standalone_script,
        ["package-release", "--rev", "7bdfe2e", "--output-dir", str(out_dir), "--no-images"],
    )
    assert no_git.returncode != 0
    assert "requires a Git repository checkout" in no_git.stderr


def test_compose_has_log_rotation_and_worker_healthcheck() -> None:
    compose_text = (DEPLOY_OPS_DIR / "docker-compose.ops.yml").read_text(encoding="utf-8")
    assert "driver: json-file" in compose_text
    assert "PIP_LOG_MAX_SIZE" in compose_text
    assert "sync_worker_runtime" in compose_text
    assert "PIP_BACKEND_IMAGE" in compose_text
    assert "PIP_FRONTEND_IMAGE" in compose_text
    assert "POSTGRES_IMAGE" in compose_text
    assert "FRONTEND_SERVER_NAMES" in compose_text


def test_verify_manifest_validates_sha256sums_and_detects_tampering(tmp_path: Path) -> None:
    bundle = tmp_path / "pip-release-rev-test"
    deploy = bundle / "deploy"
    deploy.mkdir(parents=True)
    shutil.copy2(PIP_OPS_SH, deploy / "pip-ops.sh")
    sample = deploy / "sample.txt"
    sample.write_text("clean-payload\n", encoding="utf-8")
    manifest = bundle / "RELEASE_MANIFEST.json"
    manifest.write_text(json.dumps({"schema_version": "1", "release_tag": "rev-test"}) + "\n")

    digest_sample = hashlib.sha256(sample.read_bytes()).hexdigest()
    digest_manifest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    (bundle / "SHA256SUMS").write_text(
        f"{digest_sample}  deploy/sample.txt\n{digest_manifest}  RELEASE_MANIFEST.json\n",
        encoding="utf-8",
    )

    ok = _run_ops(deploy / "pip-ops.sh", ["verify-manifest", "--manifest", str(manifest)])
    assert ok.returncode == 0, ok.stderr
    assert "Bundle integrity verified" in ok.stdout

    # Tamper with file and verify detection
    sample.write_text("tampered\n", encoding="utf-8")
    bad = _run_ops(deploy / "pip-ops.sh", ["verify-manifest", "--manifest", str(manifest)])
    assert bad.returncode != 0
    assert tarfile is not None


def test_mandatory_startup_guards_enforce_safety_without_prior_validate(tmp_path: Path) -> None:
    # 1. `up` rejects non-loopback trusted_loopback directly
    script1, env_file1 = _setup_isolated_runtime(
        tmp_path / "up_non_loopback",
        extra_env={
            "PIP_DEPLOYMENT_PROFILE": "trusted_loopback",
            "FRONTEND_BIND_HOST": "0.0.0.0",
        },
    )
    res_up = _run_ops(script1, ["--env-file", str(env_file1), "up"])
    assert res_up.returncode != 0
    assert "forbids non-loopback FRONTEND_BIND_HOST" in res_up.stderr

    # 2. `up` rejects shared_oidc directly
    script2, env_file2 = _setup_isolated_runtime(
        tmp_path / "up_shared_oidc",
        extra_env={"PIP_DEPLOYMENT_PROFILE": "shared_oidc"},
    )
    res_oidc = _run_ops(script2, ["--env-file", str(env_file2), "up"])
    assert res_oidc.returncode != 0
    assert "shared_oidc" in res_oidc.stderr

    # 3. `worker-up` rejects invalid state UID/missing credential directly
    script3, env_file3 = _setup_isolated_runtime(
        tmp_path / "worker_bad_state",
        extra_env={
            "OPS_UID": "65534",
            "GA4_CREDENTIALS_PATH": "/run/pip-secrets/missing.json",
        },
    )
    res_wk = _run_ops(script3, ["--env-file", str(env_file3), "worker-up"])
    assert res_wk.returncode != 0
    assert "OPS_STATE_DIR" in res_wk.stderr
    assert "GA4_CREDENTIALS_PATH" in res_wk.stderr
