<script lang="ts">
	/**
	 * Conflict resolution: one row per Conflict with adopt/rename/skip/cancel
	 * choices (spec 7.3/7.5 — never silent adoption). Emits resolutions.
	 * OWNER: worker B (review screens).
	 */
	import type { Conflict, ConflictResolution } from '$lib/types/scanLocations';

	let {
		conflicts,
		onresolve,
	}: { conflicts: Conflict[]; onresolve: (resolutions: ConflictResolution[]) => void } = $props();
</script>

<!-- STUB: implemented by worker B -->
<div data-stub="reconciliation-panel">{conflicts.length}{typeof onresolve}</div>
