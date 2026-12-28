---

## @{num}() Project-Specific Engineering Standards

- **Single-Write Line Limit**: NEVER write or replace `> 150` lines in a single file write/edit call; split larger updates into incremental writes, chunked appends (`Append=True`), or segmented edits.
- **Threat Model (`Honest-but-Buggy` Baseline)**:
  - **Defend**: As a local developer tool and trusted module ecosystem, defend against well-intentioned buggy modules and AI mistakes — keep one-time boundary type/schema validation, basic path traversal guards (`..`, Zip Slip, basic `is_symlink()`), atomic writes (`.tmp -> os.replace`), workspace and `config.local://` / `storage.local://` / `/readonly` isolation, package SHA-256 verification, and `--approve=<token>` / `--allow-bootstrap-mutation` gates.
  - **Over-Defense Red Line (NEVER Add Proactively)**: NEVER assume a multi-tenant adversarial sandbox or add low-level black magic (global interpreter/thread monkey-patching, stack-frame caller interception, adversarial filesystem/network micro-race defenses, opaque OS permission hacks, repetitive type boilerplate on internal trusted paths, or heavy state machines for extreme races); prefer clean architecture and add targeted defenses only for real defects.
