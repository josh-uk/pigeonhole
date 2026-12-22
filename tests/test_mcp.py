import asyncio
import os
import tempfile

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="pigeonhole-test-"))

from mcp import Client  # noqa: E402

from app import main  # noqa: E402


def call(tool: str, **args):
    async def run():
        async with Client(main.mcp_server) as client:
            return await client.call_tool(tool, args)
    return asyncio.run(run())


def test_tools_return_structured_results():
    result = call("create_script", name="mcp test", content="print('hi')")
    assert not result.is_error
    script = call("get_script", script_id=result.structured_content["id"])
    assert script.structured_content["content"] == "print('hi')"


def test_error_reasons_reach_the_client():
    missing = call("get_script", script_id=999999)
    assert missing.is_error
    assert "there is no script with id 999999" in missing.content[0].text

    bad_cron = call("create_script", name="bad", content="", schedule="nope")
    assert bad_cron.is_error
    assert "invalid cron expression" in bad_cron.content[0].text

    not_allowed = call("delete_script", script_id=1)  # deleting is off by default
    assert not_allowed.is_error
    assert "turned off in Pigeonhole's Settings" in not_allowed.content[0].text
