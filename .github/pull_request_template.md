## Summary

Describe the change and the problem it solves.

## Contract impact

- [ ] No serialized contract change
- [ ] Backward-compatible schema or runtime change
- [ ] Breaking change documented and intentionally versioned

Explain any graph, state, event, agent-packet, or lifecycle impact.

## Validation

- [ ] `python3 tools/validate_repository.py`
- [ ] `python3 tools/run_unit_tests.py discover -s plugins/pyramid-task/tests -p 'test_*.py' -v`
- [ ] `python3 tools/run_unit_tests.py discover -s tools/tests -p 'test_*.py' -v` (or `make check` to run validation and both isolated test suites)
- [ ] Relevant manual or browser checks

## Safety

Confirm that the change preserves authorization boundaries, immutable history, and archive/reset recoverability.
