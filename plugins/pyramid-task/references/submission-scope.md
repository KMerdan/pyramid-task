# Submission scope

Use only in bounded, isolated project roots. Keep one task per root throughout the checked interval. Overlapping claims share changes even if one coordinator integrates patches serially. Ignore `.pyramid/local-v1/` in Git before take. The optional check hashes files twice, including ignored files, modes, link targets and Git index entries. It excludes root Git and Pyramid metadata and known generated task documents. Store results outside the root. Include all changed project-relative paths in changed_files, including deletions and evidence. Existing unchanged edits are preserved.

A local baseline survives rejection. Implemented updates check an existing baseline automatically. Pass --scope-check explicitly to fail closed if it disappears. After implementation or release commits, Pyramid retires the local record. If cleanup fails or the file changed, inspect the reported record against the committed event before reuse. Do not resubmit an already committed update. Reconcile interrupted records against ownership and history before reuse. Never silently reset a baseline or delete unknown files.

This checks net file changes, not empty directories, resource ownership, concurrent writers or transient edits. Keep independent review and final release checks.
