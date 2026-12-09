---
trigger: always_on
---

# GitHub Account & Commit Rule

For this repository (`Tally-Agent`):
- Always use the **`somitmittal`** GitHub account for all commits and pushes.
- Before pushing, verify `gh auth status` has `somitmittal` active (`gh auth switch -u somitmittal` if needed) and use the SSH remote (`git@github.com:somitmittal/Tally-Agent.git`).
- Keep local git `user.name` set to `somitmittal`.
