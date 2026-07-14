<script lang="ts">
	/**
	 * Step 3: review/edit the proposed tree (spec section 5 step 4).
	 * Rename, change shelf count, merge units, add/delete nodes; destructive
	 * operations preview + confirm. Emits the edited proposal via onchange.
	 * OWNER: worker B (review screens).
	 */
	import type { ScanProposal } from '$lib/types/scanLocations';

	let {
		proposal,
		onchange,
	}: { proposal: ScanProposal; onchange: (edited: ScanProposal) => void } = $props();
</script>

<!-- STUB: implemented by worker B -->
<div data-stub="tree-editor">{proposal.root_name}{typeof onchange}</div>
