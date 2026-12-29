# Reviewed 97-track pose fingerprint provenance

`97_track_fingerprint.json` is the sanitized portable reviewed reference
fingerprint (derived from the preserved reviewed reference data; SHA-256
`4262f133ec3484abdba6051a6cdea8fc73a21b9101b2ba9bfab92258a1a7a9ee`).

The portable copy keeps the reviewed reference track-name list, tolerance,
fixture match counts and mismatch indices, and contains file names only rather
than machine-local absolute paths. It is used only by the optional reviewed
static-pose adapter (`Generalized.pose_directory` / `Reviewed97Profile`);
single-clip human conversion does not require it. Its SHA-256 is pinned in
`Generalized/pose_directory.py` (`FINGERPRINT_SHA256`).

The track names and fixture hashes describe compatibility data derived from
local pose fixtures; this derivation does not by itself settle redistribution
rights for the underlying pose assets or skeleton data.
