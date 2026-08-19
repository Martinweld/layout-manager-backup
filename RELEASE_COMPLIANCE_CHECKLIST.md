# Release Compliance Checklist

Use this checklist before selling licenses or offering subscriptions.

## 1. Dependency Lock and Verification

- [ ] Confirm PyMuPDF is not installed in release environment.
- [ ] Confirm runtime stack is PySide6-based.
- [ ] Save dependency snapshot:
  - `python -m pip freeze > requirements-lock.txt`

## 2. License Artifacts in Release Package

- [ ] Include this file: RELEASE_COMPLIANCE_CHECKLIST.md
- [ ] Include this file: THIRD_PARTY_NOTICES.md
- [ ] Include LGPL license text in release package:
  - LGPL v3 text
- [ ] Include any additional Qt/PySide notices required by shipped binaries.

## 3. LGPL Distribution Behavior

- [ ] Ensure packaging does not block replacing LGPL libraries.
- [ ] Do not add EULA terms that conflict with LGPL rights for LGPL components.
- [ ] If Qt/PySide code is modified, publish those modifications under LGPL.

## 4. Product and Commercial Terms

- [ ] Confirm your app code license and terms for customers.
- [ ] Define support and update policy.
- [ ] Define subscription billing and cancellation policy (if SaaS/subscription).
- [ ] Define privacy policy and data retention policy (if cloud features are used).

## 5. Technical Release QA

- [ ] App starts on clean machine.
- [ ] PDF open/render works.
- [ ] Zone create/edit/delete works.
- [ ] Layer create/rename/reorder works.
- [ ] Search works across zones and layers.
- [ ] Hyperlink and shortcut features work.
- [ ] Undo/redo works.

## 6. Publish Preparation

- [ ] Tag release in git.
- [ ] Attach release notes.
- [ ] Archive installer and checksum.
- [ ] Keep copy of exact shipped dependency versions.

## 7. Final Legal Review

- [ ] Perform final legal review for distribution model:
  - Desktop license sales
  - Subscription/SaaS
- [ ] Verify jurisdiction-specific requirements.

---

Notes:
- This checklist is an operational aid, not legal advice.
- Keep evidence of compliance tasks per release.
