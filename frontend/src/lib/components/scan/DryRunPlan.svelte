<script lang="ts">
	/**
	 * Step 4: dry-run plan display — creation summary, per-node list with
	 * D6 descriptions, warnings; confirm triggers oncommit.
	 * OWNER: worker B (review screens).
	 */
	import type { ResolvedPlan } from '$lib/types/scanLocations';

	let {
		plan,
		summary,
		oncommit,
	}: { plan: ResolvedPlan; summary: string; oncommit: () => void } = $props();
</script>

<!-- STUB: implemented by worker B -->
<div data-stub="dry-run-plan">{summary}{plan.revision}{typeof oncommit}</div>
