<script lang="ts">
	import { SvelteSet } from 'svelte/reactivity';
	/** Step 4: dry-run plan display. */
	import Button from '$lib/components/Button.svelte';
	import Card from '$lib/components/Card.svelte';
	import type { ResolvedPlan } from '$lib/types/scanLocations';

	let { plan, summary, oncommit }: { plan: ResolvedPlan; summary: string; oncommit: () => void } =
		$props();
	const expanded = new SvelteSet<string>();

	function depth(nodeId: string): number {
		let level = 0;
		let current = plan.nodes.find((node) => node.node_id === nodeId);
		const visited = new SvelteSet<string>();
		while (current?.parent_node_id && !visited.has(current.node_id)) {
			visited.add(current.node_id);
			level += 1;
			current = plan.nodes.find((node) => node.node_id === current?.parent_node_id);
		}
		return level;
	}

	function toggle(nodeId: string) {
		if (expanded.has(nodeId)) expanded.delete(nodeId);
		else expanded.add(nodeId);
	}
</script>

<div class="space-y-4">
	<Card padding="lg">
		<p class="text-h3 text-neutral-100">{summary}</p>
		<p class="mt-2 text-body-sm text-neutral-400">
			Review the exact locations and provenance that will be written to Homebox.
		</p>
	</Card>

	{#if plan.warnings.length}
		<div class="rounded-xl border border-warning-500/40 bg-warning-500/10 p-4" role="alert">
			<h3 class="font-semibold text-warning-300">Plan warnings</h3>
			<ul class="mt-2 space-y-1 text-body-sm text-warning-200">
				{#each plan.warnings as warning, index (index)}<li>• {warning}</li>{/each}
			</ul>
		</div>
	{/if}

	<Card padding="sm">
		<ul class="divide-y divide-neutral-800">
			{#each plan.nodes as node (node.node_id)}
				<li class="py-3" style={`padding-left: ${depth(node.node_id) * 1.25}rem`}>
					<div class="flex items-start gap-2">
						<span class="mt-1 text-neutral-600" aria-hidden="true">↳</span>
						<div class="min-w-0 flex-1">
							<p class="font-medium text-neutral-100">{node.name}</p>
							<p
								class:line-clamp-2={!expanded.has(node.node_id)}
								class="mt-1 whitespace-pre-line text-body-sm text-neutral-400"
							>
								{node.description}
							</p>
							{#if node.description.length > 100}<button
									type="button"
									class="mt-1 min-h-touch text-caption font-medium text-primary-400"
									onclick={() => toggle(node.node_id)}
									>{expanded.has(node.node_id) ? 'Show less' : 'Show provenance'}</button
								>{/if}
						</div>
					</div>
				</li>
			{/each}
		</ul>
	</Card>

	<Button size="lg" full onclick={oncommit}>Confirm and create locations</Button>
</div>
