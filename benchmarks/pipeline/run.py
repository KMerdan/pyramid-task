"""Pair workloads and alternate order. Failures remain in the JSONL output."""
import argparse
import json
import os
import tempfile
from time import perf_counter
from trial import Delivery, LOADS


def run(live):
    os.environ['PYRAMID_USAGE'] = 'off'
    for load in (['complement'] if live else LOADS):
        for index, seed in enumerate([17,43,89,137]):
            order = ('CD','DC')[index%2] if live else ('ABDC','BCAD','CDBA','DACB')[index]
            for arm in order:
                record = dict(live=live,load=load,seed=seed,arm=arm)
                with tempfile.TemporaryDirectory() as tmp:
                    task = Delivery(tmp,load,seed)
                    start = perf_counter()
                    try:
                        record.update(task.run(arm,live))
                        record['status'] = 'verified'
                    except Exception as exc:
                        record.update(status='failed',reason=type(exc).__name__,models=task.calls,
                                      seconds=round(perf_counter()-start,4))
                print(json.dumps(record),flush=True)


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--live',action='store_true',help='Use paid local Codex CLI sessions')
    run(parser.parse_args().live)
