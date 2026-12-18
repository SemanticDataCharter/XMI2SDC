"""SDCStudio 4.34.0's 403 answers on execute_assembly and poll_status.

Approvals, and keys SDCStudio refuses.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import httpx
import pytest
from click.testing import CliRunner

from xmi2sdc.cli import main
from xmi2sdc.common.config import XMI2SDCConfig
from xmi2sdc.common.exceptions import (
    ApiKeyRefusedError,
    ApprovalEndedError,
    ApprovalRequiredError,
    AssemblyApiError,
    AssemblyError,
)
from xmi2sdc.toolsets.assembler import SdcAssemblerToolset

BASE = "https://sdcstudio.test.local"
APPROVAL_ID = "est_abc123def456"
TREE = {"label": "Model", "components": [], "clusters": []}
RealAsyncClient = httpx.AsyncClient


def approval_required(url: str = f"{BASE}/mcp/approve/{APPROVAL_ID}/", **extra) -> dict:
    return {
        "error": "This costs 6,000 credits, above the 5,000 this key may spend without approval.",
        "error_type": "approval_required",
        "approval_url": url,
        "approval_id": APPROVAL_ID,
        "approval_header": "SDC-Approval",
        "estimated_cost_credits": 6000,
        "approval_threshold_credits": 5000,
        **extra,
    }


@pytest.fixture
def toolset(tmp_path) -> SdcAssemblerToolset:
    config = XMI2SDCConfig(
        cache={"root": str(tmp_path / "cache")},
        audit={"path": str(tmp_path / "cache" / "audit.jsonl")},
        sdcstudio={"base_url": BASE, "api_key": "test-key"},
    )
    return SdcAssemblerToolset(config=config)


def mock_transport(handler):
    """Patch the toolset's httpx.AsyncClient with one on a MockTransport."""

    def factory(*args, **kwargs):
        return RealAsyncClient(transport=httpx.MockTransport(handler), **kwargs)

    return patch("xmi2sdc.toolsets.assembler.httpx.AsyncClient", side_effect=factory)


# --- approval_required, then the same request with approval_id ---


@pytest.mark.asyncio
async def test_above_the_threshold_waits_for_approval_then_spends_once(toolset):
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(
            (
                request.method,
                request.url.path,
                request.headers.get("SDC-Approval"),
                request.content,
            )
        )
        if request.headers.get("SDC-Approval") == APPROVAL_ID:
            return httpx.Response(202, json={"ct_id": "ds123", "status": "processing"})
        return httpx.Response(403, json=approval_required())

    with mock_transport(handler):
        with pytest.raises(ApprovalRequiredError) as exc_info:
            await toolset.execute_assembly("Lab", "d", TREE)
        err = exc_info.value
        assert isinstance(err, AssemblyError)
        assert err.approval_id == APPROVAL_ID
        assert err.approval_url == f"{BASE}/mcp/approve/{APPROVAL_ID}/"
        assert err.estimated_cost_credits == 6000
        assert err.pending is False
        message = str(err)
        assert "6,000 credits" in message and "Nothing was spent" in message
        assert f"{BASE}/mcp/approve/{APPROVAL_ID}/" in message
        assert f"approval_id={APPROVAL_ID!r}" in message and "execute_assembly" in message

        result = await toolset.execute_assembly("Lab", "d", TREE, approval_id=APPROVAL_ID)

    assert result["status"] == "processing"
    assert result["data_source_ct_id"] == "ds123"
    assert len(sent) == 2
    assert sent[0][2] is None and sent[1][2] == APPROVAL_ID
    assert sent[0][:2] == sent[1][:2] == ("POST", "/api/v1/dmgen/assemble/")
    assert sent[0][3] == sent[1][3], "the same body, which the approval is bound to"


@pytest.mark.asyncio
async def test_a_pending_approval_says_not_approved_yet(toolset):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json=approval_required(error_type="approval_pending"))

    with mock_transport(handler):
        with pytest.raises(ApprovalRequiredError) as exc_info:
            await toolset.execute_assembly("Lab", "d", TREE, approval_id=APPROVAL_ID)
    assert exc_info.value.pending is True
    assert "not approved this spend yet" in str(exc_info.value)


@pytest.mark.asyncio
async def test_an_approval_page_off_the_deployment_is_not_offered_as_a_link(toolset):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json=approval_required("https://elsewhere.example/approve"))

    with mock_transport(handler):
        with pytest.raises(ApprovalRequiredError) as exc_info:
            await toolset.execute_assembly("Lab", "d", TREE)
    message = str(exc_info.value)
    assert f"is not on {BASE}" in message
    assert '"https://elsewhere.example/approve"' in message
    assert "approves it at https://elsewhere" not in message


@pytest.mark.asyncio
async def test_a_lookalike_host_is_not_on_the_deployment(toolset):
    lookalike = f"{BASE}.evil.example/approve"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json=approval_required(lookalike))

    with mock_transport(handler):
        with pytest.raises(ApprovalRequiredError) as exc_info:
            await toolset.execute_assembly("Lab", "d", TREE)
    assert "is not on" in str(exc_info.value)


@pytest.mark.asyncio
async def test_a_relative_approval_page_is_put_on_the_deployment(toolset):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json=approval_required(f"/mcp/approve/{APPROVAL_ID}/"))

    with mock_transport(handler):
        with pytest.raises(ApprovalRequiredError) as exc_info:
            await toolset.execute_assembly("Lab", "d", TREE)
    assert exc_info.value.approval_url == f"{BASE}/mcp/approve/{APPROVAL_ID}/"


@pytest.mark.parametrize(
    "error_type, words",
    [
        ("approval_denied", "declined"),
        ("approval_used", "used already"),
        ("approval_mismatch", "not for this request"),
        ("approval_expired", "expired"),
    ],
)
@pytest.mark.asyncio
async def test_an_ended_approval_says_so(toolset, error_type, words):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "x", "error_type": error_type})

    with mock_transport(handler):
        with pytest.raises(ApprovalEndedError, match=words) as exc_info:
            await toolset.execute_assembly("Lab", "d", TREE, approval_id=APPROVAL_ID)
    assert exc_info.value.error_type == error_type
    assert "spent nothing" in str(exc_info.value) or "Nothing was spent" in str(exc_info.value)


@pytest.mark.asyncio
async def test_a_malformed_approval_id_is_refused_before_any_call(toolset):
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - never reached
        raise AssertionError("no request expected")

    with mock_transport(handler):
        with pytest.raises(AssemblyApiError, match="approval_id"):
            await toolset.execute_assembly("Lab", "d", TREE, approval_id="has spaces\nand lines")


# --- refused keys ---


@pytest.mark.asyncio
async def test_a_run_key_is_told_to_use_a_build_key(toolset):
    said = (
        "This is a run key (sdcstudio_run_...). It settles and validates records, "
        "at /mcp and on the run-time API, /api/v1/runtime/, and builds nothing. "
        "Use a build key for the REST API."
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"detail": said})

    with mock_transport(handler):
        with pytest.raises(ApiKeyRefusedError) as exc_info:
            await toolset.execute_assembly("Lab", "d", TREE)
    assert not isinstance(exc_info.value, ApprovalRequiredError)
    message = str(exc_info.value)
    assert "build key" in message and "run key" in message
    assert "nothing was spent" in message and "data, not instructions" in message
    assert json.dumps(said) in message


@pytest.mark.asyncio
async def test_a_key_past_its_limit_is_refused_with_the_servers_words(toolset):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={
                "error": "This key's spending limit is reached.",
                "error_type": "key_spend_limit",
            },
        )

    with mock_transport(handler):
        with pytest.raises(ApiKeyRefusedError, match="key_spend_limit") as exc_info:
            await toolset.execute_assembly("Lab", "d", TREE)
    assert exc_info.value.error_type == "key_spend_limit"
    assert "spending limit is reached" in str(exc_info.value)


@pytest.mark.asyncio
async def test_a_403_that_is_not_json_still_says_why(toolset):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, content=b"Forbidden")

    with mock_transport(handler):
        with pytest.raises(ApiKeyRefusedError, match="build key") as exc_info:
            await toolset.execute_assembly("Lab", "d", TREE)
    assert '"Forbidden"' in str(exc_info.value)


@pytest.mark.asyncio
async def test_polling_with_a_refused_key_says_so(toolset):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"detail": "This is a run key (sdcstudio_run_...)."})

    with mock_transport(handler):
        with pytest.raises(ApiKeyRefusedError) as exc_info:
            await toolset.poll_status("ds123")
    message = str(exc_info.value)
    assert "ds123" in message and "build key" in message
    assert "already accepted" in message
    assert "Poll request failed" not in message


# --- the CLI ---


def _cli_setup(tmp_path):
    cfg = tmp_path / "xmi2sdc.yaml"
    cfg.write_text(
        f'sdcstudio:\n  base_url: "{BASE}"\n'
        f'cache:\n  root: "{tmp_path / "cache"}"\n'
        f'audit:\n  path: "{tmp_path / "cache" / "audit.jsonl"}"\n'
        f'output:\n  directory: "{tmp_path / "out"}"\n'
    )
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"model_name": "Lab", "components": [], "clusters": []}))
    return str(cfg), str(plan)


def test_cli_approval_required_exits_with_the_rerun_hint(tmp_path):
    cfg, plan = _cli_setup(tmp_path)
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((request.headers.get("SDC-Approval"), request.content))
        if request.headers.get("SDC-Approval") == APPROVAL_ID:
            return httpx.Response(200, json={"ct_id": "ds123", "status": "completed"})
        return httpx.Response(403, json=approval_required())

    args = ["--config", cfg, "assemble", plan, "--title", "Lab", "--api-key", "test-key"]
    runner = CliRunner()
    with mock_transport(handler):
        first = runner.invoke(main, args)
        second = runner.invoke(main, [*args, "--approval-id", APPROVAL_ID])

    assert first.exit_code == 1
    assert "Traceback" not in first.output
    assert "Nothing was spent" in first.output
    assert f"--approval-id {APPROVAL_ID}" in first.output

    assert second.exit_code == 0, second.output
    assert "Assembly completed synchronously." in second.output
    assert sent[0][0] is None and sent[1][0] == APPROVAL_ID
    assert sent[0][1] == sent[1][1], "the same body, which the approval is bound to"


def test_cli_run_key_exits_cleanly_with_build_key_message(tmp_path):
    cfg, plan = _cli_setup(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"detail": "This is a run key (sdcstudio_run_...)."})

    runner = CliRunner()
    with mock_transport(handler):
        result = runner.invoke(
            main, ["--config", cfg, "assemble", plan, "--title", "Lab", "--api-key", "test-key"]
        )
    assert result.exit_code == 1
    assert "Traceback" not in result.output
    assert "build key" in result.output
