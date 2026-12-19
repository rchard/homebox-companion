<script lang="ts">
	/** Step 5: commit outcome. */
	import Button from '$lib/components/Button.svelte';
	import Card from '$lib/components/Card.svelte';
	import type { CommitOutcome } from '$lib/types/scanLocations';

	let { outcome, onresume }: { outcome: CommitOutcome; onresume: () => void } = $props();
	let copied = $state<string | null>(null);

	async function copy(id: string) {
		await navigator.clipboard.writeText(id);
		copied = id;
		setTimeout(() => {
			if (copied === id) copied = null;
		}, 1500);
	}
</script>

<div class="space-y-4">
	<div
		class="rounded-xl border p-4 {outcome.state === 'done'
			? 'border-success-500/40 bg-success-500/10'
			: 'border-warning-500/40 bg-warning-500/10'}"
		role="status"
	>
		<h2 class="text-h3 {outcome.state === 'done' ? 'text-success-300' : 'text-warning-300'}">
			{outcome.state === 'done'
				? 'Locations created'
				: outcome.state === 'failed_resumable'
					? 'Creation paused — you can resume'
					: `Commit ${outcome.state}`}
		</h2>
		{#if outcome.verified_by_readback}<span
				class="mt-2 inline-flex rounded-full bg-success-500/20 px-2 py-1 text-caption font-semibold text-success-300"
				>✓ Verified by read-back</span
			>{/if}
		{#if outcome.error}<p class="mt-2 text-body-sm text-warning-200">{outcome.error}</p>{/if}
	</div>

	<Card padding="sm">
		<ul class="divide-y divide-neutral-800">
			{#each outcome.results as result (result.node_id)}
				<li class="flex items-start gap-3 py-3">
					<span
						class="mt-1 text-body {result.error
							? 'text-error-400'
							: result.skipped
								? 'text-warning-400'
								: 'text-success-400'}"
						aria-label={result.error ? 'Error' : result.skipped ? 'Skipped' : 'Created'}
						>{result.error ? '✕' : result.skipped ? '−' : '✓'}</span
					>
					<div class="min-w-0 flex-1">
						<p class="font-medium text-neutral-100">{result.node_id}</p>
						<p
							class="text-caption uppercase tracking-wide {result.error
								? 'text-error-400'
								: result.skipped
									? 'text-warning-400'
									: 'text-success-400'}"
						>
							{result.error
								? 'Error'
								: result.skipped
									? 'Skipped'
									: result.created
										? 'Created'
										: 'Complete'}
						</p>
						{#if result.error}<p class="mt-1 text-body-sm text-error-300">{result.error}</p>{/if}
						{#if result.entity_id}<button
								type="button"
								class="mt-2 flex min-h-touch max-w-full items-center gap-2 rounded-lg bg-neutral-800 px-2 text-left font-mono text-caption text-neutral-300"
								title="Copy Homebox ID"
								onclick={() => copy(result.entity_id!)}
								><span class="truncate">{result.entity_id}</span><span
									class="font-sans text-primary-400"
									>{copied === result.entity_id ? 'Copied' : 'Copy'}</span
								></button
							>{/if}
					</div>
				</li>
			{/each}
		</ul>
	</Card>

	{#if outcome.state === 'failed_resumable' || outcome.conflicts.length > 0}<Button
			size="lg"
			variant="warning"
			full
			onclick={onresume}>Resolve &amp; resume</Button
		>{/if}
</div>
