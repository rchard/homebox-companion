<script lang="ts">
	/**
	 * Step 2: name the batch root and optionally pick an existing Homebox
	 * location as its parent. OWNER: worker A (wizard).
	 */
	let {
		rootName = $bindable(''),
		parentEntityId = $bindable(null as string | null),
	}: { rootName?: string; parentEntityId?: string | null } = $props();
</script>

<!-- STUB: implemented by worker A -->
<div data-stub="root-parent-step">{rootName}{parentEntityId ?? ''}</div>
