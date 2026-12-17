# Submission scope

Use only in bounded, isolated project roots. Ignore `.pyramid/local-v1/` in Git before take. The optional check hashes files twice, including ignored files, modes, link targets and Git index entries. It excludes root Git and Pyramid metadata and known generated task documents. Store results outside the root. Include all changed project-relative paths in changed_files, including deletions and evidence. Existing unchanged edits are preserved.

A local baseline survives rejection. Implemented updates check an existing baseline automatically. Pass --scope-check explicitly to fail closed if it disappears. Successful implementation or release retires that record. Reconcile interrupted records against ownership and history before reuse. Never silently reset a baseline or delete unknown files.

This checks net file changes, not empty directories, resource ownership, concurrent writers or transient edits. Keep independent review and final release checks.
