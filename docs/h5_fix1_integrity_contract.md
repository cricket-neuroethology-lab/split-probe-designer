# H5-FIX1 integrity contracts

Scientific scheduling and ranking remain unchanged. Native exports must retain persisted display_candidate_subset rank order, including relative order for supported subset exports. Caller rows are validated and rejected rather than silently sorted. Native F6 bytes, archived exports and reopened publication receipts independently enforce the same authority.

New publication markers seal intent fields under H5_FIX1_PUBLICATION_INTENT_V1: run/context, destination/parent, export digest, ordered candidate IDs, settings, stage name and historical/archive intent. Mutable staging/state/revision progress is separate. Receipts check actual parent and destination inode plus native archive/F6. Valid old publication records remain unchanged and explicitly classified LEGACY_V1_LIVE_PARENT_AND_F6_VALIDATED. Invalid records never silently downgrade to historical success.

Query IDs use the existing declared bounded printable ASCII grammar: nonempty, at most128 bytes, no whitespace/control/@ anywhere, and unique within the request. Percent and pipe remain supported via canonical percent escaping. Unicode/spaces belong to display names, not query IDs. This does not alter biological normalization or imply hostile same-UID guarantees.

H5-FIX1 implementation verification is separate from independent H5-IA2, M3 capacity, owner production approval and Mac publication. The worker ceiling3 is not a3-worker qualification.
