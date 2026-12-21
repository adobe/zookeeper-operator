"""Exercise the complete version helper against temporary Gradle files."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ZookeeperVersionTest(unittest.TestCase):
    def test_reads_one_stable_version_and_rejects_missing_or_ambiguous_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "scripts").mkdir()
            (root / "docker/zu").mkdir(parents=True)
            script = root / "scripts/zookeeper-version.sh"
            shutil.copyfile(ROOT / "scripts/zookeeper-version.sh", script)
            for contents, expected in (
                ('val zookeeperVersion = "9.8.7"\n', "9.8.7\n"),
                ("", None),
                ('val zookeeperVersion = "latest"\n', None),
                ('val zookeeperVersion = "9.8.7-rc1"\n', None),
                ('val zookeeperVersion = "9.8.7"\nval zookeeperVersion = "9.8.8"\n', None),
            ):
                with self.subTest(contents=contents):
                    (root / "docker/zu/build.gradle.kts").write_text(contents)
                    result = subprocess.run(
                        ["bash", str(script)], cwd=root / "scripts",
                        text=True, capture_output=True,
                    )
                    if expected is not None:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout, expected)
                    else:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
