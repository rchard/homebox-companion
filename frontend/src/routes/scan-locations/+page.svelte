<script lang="ts">
	/**
	 * Scan Locations wizard: photos -> root/parent -> analyze -> review/edit
	 * -> dry run -> commit -> results (spec section 5). OWNER: worker A —
	 * replace this stub with the wizard state machine wiring the scan
	 * components and the scanLocations API client.
	 */
	import UploadStep from '$lib/components/scan/UploadStep.svelte';
	import RootParentStep from '$lib/components/scan/RootParentStep.svelte';
	import TreeEditor from '$lib/components/scan/TreeEditor.svelte';
	import DryRunPlan from '$lib/components/scan/DryRunPlan.svelte';
	import CommitResults from '$lib/components/scan/CommitResults.svelte';
	import ReconciliationPanel from '$lib/components/scan/ReconciliationPanel.svelte';
	import type { StagedPhoto } from '$lib/types/scanLocations';

	let photos = $state<StagedPhoto[]>([]);
	let rootName = $state('');
	let parentEntityId = $state<string | null>(null);

	// Referenced to keep the stub compiling until worker A wires the steps.
	void UploadStep;
	void RootParentStep;
	void TreeEditor;
	void DryRunPlan;
	void CommitResults;
	void ReconciliationPanel;
</script>

<!-- STUB: implemented by worker A -->
<div data-stub="scan-locations-page">
	<UploadStep bind:photos />
	<RootParentStep bind:rootName bind:parentEntityId />
</div>
