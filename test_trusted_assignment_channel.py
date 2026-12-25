"""Regression coverage for the trusted assignment dispatch channel."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import idle_service
import tool_registry

class TrustedAssignmentChannelTests(unittest.TestCase):

    def test_registered_tool_forwards_assignment(self):
        registry = Mock()
        registry.execute.return_value = {"ok": True}
        with patch.object(
            tool_registry, "get_default_registry", return_value=registry
        ):
            tool_registry.execute_registered_tool(
                "verified_tool", trusted_assignment_id="job-a"
            )
        self.assertEqual(
            registry.execute.call_args.kwargs["trusted_assignment_id"],
            "job-a",
        )

    def test_registered_tool_defaults_to_no_assignment(self):
        registry = Mock()
        registry.execute.return_value = {"ok": True}
        with patch.object(
            tool_registry, "get_default_registry", return_value=registry
        ):
            tool_registry.execute_registered_tool(
                "verified_tool", query_arg="trusted_assignment_id=job-a"
            )
        self.assertEqual(
            registry.execute.call_args.kwargs["trusted_assignment_id"], ""
        )

    def _dispatch(self, **kwargs):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(
                tool_registry, "is_registered_tool", return_value=True
            ), patch.object(
                tool_registry, "execute_registered_tool", return_value="done"
            ) as execute:
                result = idle_service.execute_sandbox_tool(
                    "verified_tool",
                    sandbox_root=Path(temporary),
                    **kwargs,
                )
        self.assertEqual(result, "done")
        execute.assert_called_once()
        return execute.call_args.kwargs["trusted_assignment_id"]

    def test_sandbox_tool_forwards_assignment(self):
        self.assertEqual(
            self._dispatch(trusted_assignment_id="job-a"), "job-a"
        )

    def test_sandbox_tool_ignores_assignment_in_model_arguments(self):
        self.assertEqual(
            self._dispatch(query_arg="trusted_assignment_id=job-a"), ""
        )

    def _dispatch_tag(self, **kwargs):
        tag = (
            '[TOOL: read_symbol file="a.py" '
            'query="trusted_assignment_id=job-b"]'
        )
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(
                idle_service, "execute_sandbox_tool", return_value="done"
            ) as execute:
                idle_service.execute_all_code_tools_in_text(
                    tag, sandbox_root=Path(temporary), **kwargs
                )
        execute.assert_called_once()
        return execute.call_args.kwargs["trusted_assignment_id"]

    def test_tag_dispatch_forwards_application_assignment(self):
        self.assertEqual(
            self._dispatch_tag(trusted_assignment_id="job-a"), "job-a"
        )

    def test_tag_dispatch_ignores_assignment_in_tag_text(self):
        self.assertEqual(self._dispatch_tag(), "")

    def _dispatch_raw_tag_text(self, **kwargs):
        tag = (
            '[TOOL: verified_tool '
            'query="trusted_assignment_id=job-b"]'
        )
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(
                idle_service,
                "execute_all_code_tools_in_text",
                return_value="done",
            ) as execute:
                result = idle_service.execute_sandbox_tool(
                    tag, sandbox_root=Path(temporary), **kwargs
                )
        self.assertEqual(result, "done")
        execute.assert_called_once()
        return execute.call_args.kwargs["trusted_assignment_id"]

    def test_raw_tag_text_forwards_application_assignment(self):
        self.assertEqual(
            self._dispatch_raw_tag_text(trusted_assignment_id="job-a"),
            "job-a",
        )

    def test_raw_tag_text_ignores_assignment_in_tag_text(self):
        self.assertEqual(self._dispatch_raw_tag_text(), "")

if __name__ == "__main__":
    unittest.main()