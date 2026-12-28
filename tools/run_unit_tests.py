"""Run unittest with a disposable inventory, including CLI subprocesses."""
import os
import subprocess
import sys
import tempfile


def main():
    with tempfile.TemporaryDirectory(prefix="pyramid-test-inventory-") as directory:
        env = dict(os.environ, PYRAMID_INVENTORY_DIR=directory)
        return subprocess.call([sys.executable, "-m", "unittest", *sys.argv[1:]], env=env)


if __name__ == "__main__":
    raise SystemExit(main())
