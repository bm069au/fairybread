"""Static checks for trusted job ID forwarding in Round 2 dispatch."""

import ast
from pathlib import Path
import symtable
import unittest

JOB_NAME = "_pw_turn_jid"
DISPATCHERS = {"execute_all_code_tools_in_text", "execute_sandbox_tool"}

class Round2AssignmentScopeTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        path = Path(__file__).with_name("orchestrator.py")
        cls.source = path.read_text(encoding="utf-8-sig")

    def test_round2_dispatch_forwards_trusted_job(self):
        seen = set()
        for node in ast.walk(ast.parse(self.source)):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in DISPATCHERS
                and node.args
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id == "_unquoted_r2"
            ):
                continue
            seen.add(node.func.id)
            keywords = {item.arg: item.value for item in node.keywords}
            value = keywords.get("trusted_assignment_id")
            self.assertIsInstance(value, ast.Name)
            self.assertEqual(value.id, JOB_NAME)
        self.assertEqual(seen, DISPATCHERS)

    def test_job_id_never_resolves_as_a_global(self):
        """A global lookup would raise a NameError hidden by the caller."""
        references = 0
        pending = list(
            symtable.symtable(
                self.source, "orchestrator.py", "exec"
            ).get_children()
        )
        while pending:
            table = pending.pop()
            pending.extend(table.get_children())
            if JOB_NAME not in table.get_identifiers():
                continue
            references += 1
            self.assertFalse(
                table.lookup(JOB_NAME).is_global(),
                f"{JOB_NAME} is global in {table.get_name()} "
                f"(line {table.get_lineno()})",
            )
        self.assertGreater(references, 0)

if __name__ == "__main__":
    unittest.main()