"""Observe operation boundary peaks independently of timed runs."""
import json
import shutil
from unittest.mock import patch

import storage_46_fixtures as fx


def trace():
    fx.select(fx.ROOT / "plugins/pyramid-task")
    import pyramid_cold as cold
    import pyramid_core as core
    import pyramid_packing as packer
    import pyramid_storage_transaction as tx

    with fx.basic() as case:
        root = case.root.resolve()
        fx.external_evidence(root)
        fx.single_intent(case, fx.SIZE["cycles"])
        name, _ = fx.successive(case)
        source = root / ".pyramid/archives" / name
        snap = fx.capture(source)
        history = fx.digest(root / ".pyramid/history/records")
        backup = root.parent / "independent-copy"
        results = {}

        def measure(operation, module, callback):
            observations = []

            def sample(label):
                stats = fx.usage(root)
                if backup.is_dir():
                    assert backup.stat().st_dev == root.stat().st_dev
                    stats["allocated"] += fx.usage(backup)["allocated"]
                observations.append((label, stats["allocated"], stats["volume_free"]))

            sample("initial")
            with patch.object(module, "boundary", sample):
                callback()
            sample("final")
            _, base, free = observations[0]
            results[operation] = dict(samples=len(observations),
                                      peak=max(v for _, v, _ in observations) - base,
                                      retained=observations[-1][1] - base,
                                      volume_free_delta=observations[-1][2] - free)

        measure("pack", packer, lambda: packer.pack(root, name))
        shutil.copytree(cold.package(root, name), backup)
        preview = cold.offload(root, name, backup)
        measure("offload_with_backup_in_place", tx, lambda: cold.offload(
            root, name, backup, apply=True, exclusive=True, expected=preview["expected"]))
        measure("restore", tx, lambda: core.restore_project(root, name, "owner", "rollback"))
        fx.prove_restore(root, snap, history)
        measure("materialize", tx, lambda: cold.materialize(root, name))
        assert fx.capture(source) == snap
        return results


if __name__ == "__main__":
    print(json.dumps(trace(), sort_keys=True))
