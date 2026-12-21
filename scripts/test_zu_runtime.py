"""Test the actual shell wrapper, substituting only the Java process."""

import os
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ZuRuntimeTest(unittest.TestCase):
    def run_zu(self, java, **options):
        env = {key: value for key, value in os.environ.items()
               if key not in ("ZK_CLIENT_HEAP", "CLIENT_JVMFLAGS", "ZK_OPTIONS")}
        return subprocess.run(
            ["bash", "-c", 'source "$1"; shift; java() { ' + java + '; }; zkRunZu "$@"',
             "test", str(ROOT / "docker/bin/zookeeperFunctions.sh"),
             "sync", "localhost:2181", "/path with spaces"],
            env={**env, **options}, text=True, capture_output=True,
        )

    def test_preserves_arguments_and_forwards_jvm_options(self):
        options = {
            "ZK_CLIENT_HEAP": "384",
            "CLIENT_JVMFLAGS": "-Dcustom.one=1 -Dcustom.two=2",
            "ZK_OPTIONS": "-Dzookeeper.client.secure=true",
        }
        for env in ({}, options):
            with self.subTest(env=env):
                result = self.run_zu('printf "%s\\0" "$@"', **env)
                self.assertEqual(result.returncode, 0, result.stderr)
                args = result.stdout.rstrip("\0").split("\0")
                # Contract assertions, not a snapshot of every default JVM flag.
                self.assertEqual(args[-3:], ["sync", "localhost:2181", "/path with spaces"])
                self.assertIn("-jar", args[:-3])
                if env:
                    for option in ("-Xmx384m", "-Dcustom.one=1", "-Dcustom.two=2",
                                   "-Dzookeeper.client.secure=true"):
                        self.assertIn(option, args[:-3])

    def test_propagates_java_failure(self):
        self.assertEqual(self.run_zu("return 17").returncode, 17)


if __name__ == "__main__":
    unittest.main()
