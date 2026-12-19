<script lang="ts">
	/**
	 * Step 2: name the batch root and optionally pick an existing Homebox
	 * location as its parent.
	 */
	import { onMount } from 'svelte';
	import { locations } from '$lib/api/locations';
	import type { Location, LocationTreeNode } from '$lib/types';
	import Loader from '$lib/components/Loader.svelte';
	let {
		rootName = $bindable(''),
		parentEntityId = $bindable(null as string | null),
	}: { rootName?: string; parentEntityId?: string | null } = $props();

	let tree = $state<LocationTreeNode[]>([]);
	let loading = $state(true);
	let loadError = $state('');

	onMount(loadTree);

	async function loadTree() {
		loading = true;
		loadError = '';
		try {
			tree = await locations.tree();
		} catch {
			loadError = 'Could not load existing locations.';
		} finally {
			loading = false;
		}
	}

	function flatten(nodes: Location[], depth = 0): Array<{ node: Location; depth: number }> {
		return nodes.flatMap((node) => [{ node, depth }, ...flatten(node.children ?? [], depth + 1)]);
	}
</script>

<section class="space-y-6">
	<div>
		<h2 class="text-h3 font-semibold text-neutral-100">Choose a destination</h2>
		<p class="mt-1 text-body-sm text-neutral-400">
			The new batch root is always created. Optionally place it inside an existing location.
		</p>
	</div>
	<label class="block">
		<span class="mb-2 block font-medium text-neutral-200"
			>Root location name <span class="text-error-400">*</span></span
		>
		<input
			bind:value={rootName}
			maxlength="255"
			required
			placeholder="Garage East"
			class="min-h-touch w-full rounded-xl border border-neutral-700 bg-neutral-900 px-4 text-neutral-100 outline-none focus:border-primary-500 focus:ring-2 focus:ring-primary-500/20"
		/>
		<span class="mt-1 block text-right text-caption text-neutral-500">{rootName.length}/255</span>
	</label>

	<fieldset>
		<legend class="mb-2 font-medium text-neutral-200"
			>Existing parent <span class="font-normal text-neutral-500">(optional)</span></legend
		>
		<div class="max-h-72 overflow-y-auto rounded-xl border border-neutral-700 bg-neutral-900 p-2">
			<label
				class="flex min-h-touch cursor-pointer items-center gap-3 rounded-lg px-3 hover:bg-neutral-800"
			>
				<input
					type="radio"
					bind:group={parentEntityId}
					value={null}
					class="size-4 accent-primary-500"
				/>
				<span class="text-neutral-200">Top level</span>
			</label>
			{#if loading}
				<div class="p-6"><Loader size="sm" message="Loading locations…" /></div>
			{:else if loadError}
				<div class="p-3 text-body-sm text-error-400">
					{loadError} <button type="button" class="underline" onclick={loadTree}>Retry</button>
				</div>
			{:else}
				{#each flatten(tree) as entry (entry.node.id)}
					<label
						class="flex min-h-touch cursor-pointer items-center gap-3 rounded-lg pr-3 hover:bg-neutral-800"
						style={`padding-left: ${entry.depth * 1.25 + 0.75}rem`}
					>
						<input
							type="radio"
							bind:group={parentEntityId}
							value={entry.node.id}
							class="size-4 shrink-0 accent-primary-500"
						/>
						<span class="text-neutral-200">{entry.node.name}</span>
					</label>
				{/each}
			{/if}
		</div>
	</fieldset>
</section>
