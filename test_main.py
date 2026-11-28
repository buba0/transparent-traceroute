import contextlib
import csv
import io
import ipaddress
import json
import socket
import unittest
from unittest.mock import Mock, patch

import main


class ReverseDNSTests(unittest.TestCase):
    def run_cli(self, options=(), dns_error=False):
        """Run the real CLI/output path with fake network and database I/O."""
        db = Mock()
        db.describe.side_effect = lambda ip: {
            "ip": str(ip), "version": ip.version, "kind": "private",
            "note": "private / local network"
        }

        def trace(target, max_hops, database, resolver, on_hop):
            hop = main.make_hop(main.parse_hop("1  192.168.1.1  1 ms  2 ms  3 ms"),
                                database, resolver)
            on_hop(hop)
            return [hop], False

        def mtr(hops, count, interval, timeout, on_round):
            stats = [main.HopStats() for _ in hops]
            return stats, 1, False

        output = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch("sys.argv", ["main.py", "192.168.1.1", *options]))
            stack.enter_context(patch.object(main, "load_config", return_value={
                "tables_v4": "all_ipv4", "tables_v6": "all_ipv6"}))
            stack.enter_context(patch.object(main, "GeoDB", return_value=db))
            stack.enter_context(patch.object(main, "resolve_target", return_value=
                                             ipaddress.ip_address("192.168.1.1")))
            stack.enter_context(patch.object(main, "ping_once", return_value=1.0))
            stack.enter_context(patch.object(main, "run_traceroute", side_effect=trace))
            stack.enter_context(patch.object(main, "run_mtr", side_effect=mtr))
            lookup = stack.enter_context(patch.object(main.socket, "gethostbyaddr",
                return_value=("router.example", [], ["192.168.1.1"]),
                side_effect=socket.herror("no PTR") if dns_error else None))
            stack.enter_context(contextlib.redirect_stdout(output))
            stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
            main.main()
        db.close.assert_called_once()
        return output.getvalue(), lookup

    def test_default_hostname_in_every_output_mode(self):
        for live in ([], ["--mtr", "--count", "1"]):
            for fmt in ([], ["--json"], ["--csv"]):
                with self.subTest(live=live, fmt=fmt):
                    output, lookup = self.run_cli([*live, *fmt])
                    lookup.assert_called_once_with("192.168.1.1")
                    self.assertIn("192.168.1.1", output)
                    if fmt == ["--json"]:
                        self.assertEqual(json.loads(output)["hops"][0]["ips"][0]
                                         ["hostname"], "router.example")
                    elif fmt == ["--csv"]:
                        self.assertEqual(next(csv.DictReader(io.StringIO(output)))
                                         ["hostname"], "router.example")
                    else:
                        self.assertIn(" | router.example", output)

    def test_no_resolve_skips_dns(self):
        output, lookup = self.run_cli(["--no-resolve", "--json"])
        lookup.assert_not_called()
        self.assertNotIn("hostname", json.loads(output)["hops"][0]["ips"][0])

    def test_explicit_resolve_still_works(self):
        output, lookup = self.run_cli(["--resolve"])
        lookup.assert_called_once()
        self.assertIn("router.example", output)

    def test_missing_ptr_preserves_hop(self):
        output, lookup = self.run_cli(["--json"], dns_error=True)
        info = json.loads(output)["hops"][0]["ips"][0]
        self.assertEqual(info["ip"], "192.168.1.1")
        self.assertIsNone(info["hostname"])


if __name__ == "__main__":
    unittest.main()
