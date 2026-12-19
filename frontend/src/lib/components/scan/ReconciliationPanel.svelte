<script lang="ts">
	/** Conflict resolution. */
	import Button from '$lib/components/Button.svelte';
	import Card from '$lib/components/Card.svelte';
	import type { Conflict, ConflictResolution, ResolutionAction } from '$lib/types/scanLocations';

	let {
		conflicts,
		onresolve,
	}: { conflicts: Conflict[]; onresolve: (resolutions: ConflictResolution[]) => void } = $props();
	type Draft = { action: ResolutionAction | ''; newName: string };
	let drafts = $state<Record<number, Draft>>({});

	function draft(index: number): Draft {
		return drafts[index] ?? { action: '', newName: '' };
	}
	function choose(index: number, action: ResolutionAction) {
		drafts = { ...drafts, [index]: { ...draft(index), action } };
	}
	function rename(index: number, newName: string) {
		drafts = { ...drafts, [index]: { ...draft(index), newName } };
	}
	const ready = $derived(
		conflicts.every((conflict, index) => {
			const value = draft(index);
			return (
				conflict.node_id !== null &&
				value.action !== '' &&
				(value.action !== 'rename' || value.newName.trim().length > 0) &&
				(value.action !== 'adopt' || conflict.entity_id !== null)
			);
		})
	);

	function submit() {
		if (!ready) return;
		const resolutions: ConflictResolution[] = conflicts.map((conflict, index) => {
			const value = draft(index);
			return {
				node_id: conflict.node_id!,
				action: value.action as ResolutionAction,
				new_name: value.action === 'rename' ? value.newName.trim() : null,
				adopt_entity_id: value.action === 'adopt' ? conflict.entity_id : null,
			};
		});
		onresolve(resolutions);
	}
</script>

<div class="space-y-4">
	<div
		class="rounded-xl border border-warning-500/40 bg-warning-500/10 p-4 text-body-sm text-warning-200"
	>
		<strong class="text-warning-300">Adoption is always explicit.</strong> Adopting links an existing
		Homebox location to this scan instead of creating a new one. It is never done automatically.
	</div>

	{#each conflicts as conflict, index (`${conflict.kind}-${conflict.node_id}-${index}`)}
		<Card padding="md">
			<div class="flex flex-wrap items-center gap-2">
				<span
					class="rounded-full bg-neutral-800 px-2 py-1 text-caption font-semibold uppercase tracking-wide text-neutral-300"
					>{conflict.kind.replaceAll('_', ' ')}</span
				>
				{#if conflict.node_id}<code class="text-caption text-neutral-500">{conflict.node_id}</code
					>{/if}
			</div>
			<p class="mt-3 text-body-sm text-neutral-300">{conflict.detail}</p>
			<fieldset class="mt-4">
				<legend class="text-caption font-medium uppercase tracking-wide text-neutral-400"
					>Choose an action</legend
				>
				<div class="mt-2 grid grid-cols-2 gap-2">
					{#if conflict.entity_id}<label
							class="flex min-h-touch items-center gap-2 rounded-xl border border-neutral-700 p-3 text-body-sm text-neutral-200"
							><input
								type="radio"
								name={`resolution-${index}`}
								checked={draft(index).action === 'adopt'}
								onchange={() => choose(index, 'adopt')}
							/>Adopt existing</label
						>{/if}
					<label
						class="flex min-h-touch items-center gap-2 rounded-xl border border-neutral-700 p-3 text-body-sm text-neutral-200"
						><input
							type="radio"
							name={`resolution-${index}`}
							checked={draft(index).action === 'rename'}
							onchange={() => choose(index, 'rename')}
						/>Rename</label
					>
					<label
						class="flex min-h-touch items-center gap-2 rounded-xl border border-neutral-700 p-3 text-body-sm text-neutral-200"
						><input
							type="radio"
							name={`resolution-${index}`}
							checked={draft(index).action === 'skip'}
							onchange={() => choose(index, 'skip')}
						/>Skip</label
					>
					<label
						class="flex min-h-touch items-center gap-2 rounded-xl border border-neutral-700 p-3 text-body-sm text-neutral-200"
						><input
							type="radio"
							name={`resolution-${index}`}
							checked={draft(index).action === 'cancel'}
							onchange={() => choose(index, 'cancel')}
						/>Cancel commit</label
					>
				</div>
			</fieldset>
			{#if draft(index).action === 'rename'}
				<label class="mt-3 block text-body-sm text-neutral-300" for={`new-name-${index}`}
					>New location name</label
				>
				<input
					id={`new-name-${index}`}
					required
					aria-invalid={draft(index).newName.trim().length === 0}
					class="mt-1 min-h-touch w-full rounded-xl border border-neutral-700 bg-neutral-950 px-3 text-neutral-100 focus:border-primary-500 focus:outline-none"
					value={draft(index).newName}
					oninput={(event) => rename(index, event.currentTarget.value)}
				/>
				{#if draft(index).newName.trim().length === 0}<p class="mt-1 text-caption text-error-400">
						Enter a non-empty name.
					</p>{/if}
			{/if}
			{#if conflict.node_id === null}<p class="mt-3 text-caption text-error-400">
					This conflict has no node identifier and cannot be resolved here.
				</p>{/if}
		</Card>
	{/each}

	<Button size="lg" full disabled={!ready} onclick={submit}>Apply resolutions</Button>
	{#if !ready}<p class="text-center text-caption text-neutral-500">
			Choose a valid action for every conflict to continue.
		</p>{/if}
</div>
