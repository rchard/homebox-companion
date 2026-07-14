<script lang="ts">
	/**
	 * Step 5: commit outcome — per-node results with Homebox ids, read-back
	 * verification badge, resume entry point on failure.
	 * OWNER: worker B (review screens).
	 */
	import type { CommitOutcome } from '$lib/types/scanLocations';

	let {
		outcome,
		onresume,
	}: { outcome: CommitOutcome; onresume: () => void } = $props();
</script>

<!-- STUB: implemented by worker B -->
<div data-stub="commit-results">{outcome.state}{typeof onresume}</div>
