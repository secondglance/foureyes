import asyncio
import json
import os
import sys

import pytest

from test_scan import commit, git, repo

pytest.importorskip("mcp")
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def call(session, tool, arguments, *, error=False):
    result = await session.call_tool(tool, arguments)
    assert result.isError is error
    body = result.content[0].text
    assert len(body) < 3000
    assert json.loads(body) == result.structuredContent
    return result.structuredContent


def test_stdio_tools_use_committed_authority_and_keep_the_checkout_unchanged(repo):
    base = (
        "* @fallback\n"
        "/ci/ @example/platform\n"
        + "".join(f"/group{i}.txt @owner{i}\n" for i in range(6))
    )
    files = {f"group{i}.txt": "" for i in range(6)}
    ref = commit(repo, {**files, ".github/CODEOWNERS": base, "ci/build.yml": "", "ci/test.yml": ""})
    proposal = base + "/ci/\n" + "".join(f"/group{i}.txt @new-owner\n" for i in range(6))
    (repo / ".github/CODEOWNERS").write_text("* @uncommitted\n", encoding="utf-8")
    before = git(repo, "status", "--porcelain")
    index = (repo / ".git/index").read_bytes()
    objects = set((repo / ".git/objects").rglob("*"))

    async def exercise():
        temp = str(repo.parent)
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "foureyes", "mcp", str(repo)],
            env={**os.environ, "TEMP": temp, "TMP": temp, "TMPDIR": temp},
        )
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert {tool.name for tool in tools} == {"scan", "check", "explain"}
            assert all(tool.annotations.readOnlyHint and not tool.annotations.openWorldHint for tool in tools)

            summary = await call(session, "scan", {})
            assert summary["commit"] == ref
            assert summary["counts"] == {"total": 9, "owned": 9, "unowned": 0, "single_individual": 7, "team_owned": 2}
            assert summary["source"] == ".github/CODEOWNERS"
            assert "paths" not in summary

            assert (await call(session, "check", {"codeowners": base}))["status"] == "no_authority_change"
            delta = await call(session, "check", {"codeowners": proposal})
            assert delta["status"] == "authority_changed"
            assert delta["counts"] == {
                "affected_paths": 8, "gaining_owners": 1, "losing_owners": 7, "newly_unowned": 2,
                "newly_single_owner": 0,
            }
            assert delta["next_offset"] == len(delta["groups"]) == 5
            assert delta["group_count"] == 7
            assert delta["groups"][0]["sample_paths"] == ["ci/build.yml", "ci/test.yml"]
            page = await call(session, "check", {"codeowners": proposal, "ref": ref, "offset": 5})
            assert len(page["groups"]) == 2
            assert page["next_offset"] is None

            detail = await call(session, "explain", {"path": "ci/build.yml", "codeowners": proposal})
            assert detail["tracked"] and detail["authority_changed"]
            assert detail["current"] == {"line": 2, "owner_count": 1, "owners": ["@example/platform"]}
            assert detail["proposed"] == {"line": 9, "owner_count": 0, "owners": []}
            assert not (await call(session, "explain", {"path": "ci/future.yml"}))["tracked"]
            await call(session, "explain", {"path": "../outside"}, error=True)
            await call(session, "scan", {"ref": "--help"}, error=True)

    asyncio.run(asyncio.wait_for(exercise(), timeout=120))
    assert git(repo, "status", "--porcelain") == before
    assert (repo / ".git/index").read_bytes() == index
    assert set((repo / ".git/objects").rglob("*")) == objects
