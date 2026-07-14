"""Scan Locations mode: photo-derived Homebox location trees.

Contracts live in models.py. Behavior modules:
- validation.py: LLM response schema, deterministic validation/repair,
  normalization, node_id assignment (spec 6.2-6.3).
- store.py: persisted scan jobs with ownership, revisions, atomic journal,
  expiry (spec 4.1, 7.3).
- commit.py: dry-run snapshot + collision policy, journaled commit with
  read-back verification, resume, drift guard (spec 7.2-7.5).
"""
