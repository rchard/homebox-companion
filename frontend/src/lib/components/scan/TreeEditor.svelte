<script lang="ts">
	import { SvelteSet } from 'svelte/reactivity';
	import { createUuidV4 } from '$lib/utils/uuid';
	/**
	 * Step 3: review/edit the proposed tree (spec section 5 step 4).
	 * Rename, change shelf count, merge units, add/delete nodes; destructive
	 * operations preview + confirm. Emits the edited proposal via onchange.
	 */
	import Button from '$lib/components/Button.svelte';
	import Card from '$lib/components/Card.svelte';
	import ConfirmDialog from '$lib/components/ConfirmDialog.svelte';
	import type { Observation, ScanProposal, ScanShelf, ScanUnit } from '$lib/types/scanLocations';

	let { proposal, onchange }: { proposal: ScanProposal; onchange: (edited: ScanProposal) => void } =
		$props();

	type Pending = { title: string; message: string; label: string; apply: () => void };
	let pending = $state<Pending | null>(null);
	let mergeSource = $state<string | null>(null);
	let mergeSurvivor = $state<string | null>(null);
	let mergeChoices = $state<Record<number, string>>({});

	const manualId = () => `manual-${createUuidV4()}`;
	const defaultShelf = (number: number): ScanShelf => ({
		node_id: manualId(),
		number,
		label: `Shelf ${number}`,
		evidence_frames: [],
		visibility: 'uncertain',
		confidence: 'low',
		user_named: false,
		manual: true,
	});

	function normalizedUnits(units: ScanUnit[]): ScanUnit[] {
		return units.map((unit, index) => ({
			...unit,
			order: index + 1,
			name: unit.user_named ? unit.name : `ShelfStor${index + 1}`,
			shelves: unit.shelves.map((shelf, shelfIndex) => ({
				...shelf,
				number: shelfIndex + 1,
				label: shelf.user_named ? shelf.label : `Shelf ${shelfIndex + 1}`,
			})),
			shelf_count: unit.shelves.length,
		}));
	}

	function emit(units: ScanUnit[], rootName = proposal.root_name) {
		onchange({ ...proposal, root_name: rootName, units: normalizedUnits(units) });
	}

	function renameRoot(name: string) {
		onchange({ ...proposal, root_name: name });
	}

	function updateUnit(nodeId: string, change: (unit: ScanUnit) => ScanUnit) {
		emit(proposal.units.map((unit) => (unit.node_id === nodeId ? change(unit) : unit)));
	}

	// Inline edit handlers (rename + user_named) preserve the stable node_id.
	function renameUnit(nodeId: string, name: string) {
		updateUnit(nodeId, (unit) => ({ ...unit, name, user_named: true }));
	}

	function renameShelf(unitId: string, shelfId: string, label: string) {
		updateUnit(unitId, (unit) => ({
			...unit,
			shelves: unit.shelves.map((shelf) =>
				shelf.node_id === shelfId ? { ...shelf, label, user_named: true } : shelf
			),
		}));
	}

	function increase(unit: ScanUnit) {
		updateUnit(unit.node_id, (current) => ({
			...current,
			shelves: [...current.shelves, defaultShelf(current.shelves.length + 1)],
		}));
	}

	function decrease(unit: ScanUnit) {
		const shelf = unit.shelves.at(-1);
		if (!shelf) return;
		const apply = () =>
			updateUnit(unit.node_id, (current) => ({
				...current,
				shelves: current.shelves.slice(0, -1),
			}));
		if (shelf.user_named) {
			pending = {
				title: 'Remove named shelf?',
				message: `Remove top shelf “${shelf.label}”? This user-authored label will be lost.`,
				label: 'Remove shelf',
				apply,
			};
		} else apply();
	}

	function addUnit() {
		const order = proposal.units.length + 1;
		emit([
			...proposal.units,
			{
				node_id: manualId(),
				name: `ShelfStor${order}`,
				order,
				shelf_count: 0,
				observations: [],
				shelves: [],
				needs_review: false,
				user_named: false,
				manual: true,
			},
		]);
	}

	function addShelf(unit: ScanUnit) {
		updateUnit(unit.node_id, (current) => ({
			...current,
			shelves: [...current.shelves, defaultShelf(current.shelves.length + 1)],
		}));
	}

	function confirmDeleteUnit(unit: ScanUnit) {
		pending = {
			title: 'Delete storage unit?',
			message: `Delete “${unit.name}” and its ${unit.shelves.length} ${unit.shelves.length === 1 ? 'shelf' : 'shelves'}?`,
			label: 'Delete unit',
			apply: () => emit(proposal.units.filter((candidate) => candidate.node_id !== unit.node_id)),
		};
	}

	function confirmDeleteShelf(unit: ScanUnit, shelf: ScanShelf) {
		pending = {
			title: 'Delete shelf?',
			message: `Delete “${shelf.label}” from “${unit.name}”?`,
			label: 'Delete shelf',
			apply: () =>
				updateUnit(unit.node_id, (current) => ({
					...current,
					shelves: current.shelves.filter((item) => item.node_id !== shelf.node_id),
				})),
		};
	}

	function startMerge(source: ScanUnit) {
		mergeSource = source.node_id;
		mergeSurvivor = proposal.units.find((unit) => unit.node_id !== source.node_id)?.node_id ?? null;
		mergeChoices = {};
	}

	function union<T>(left: T[], right: T[]): T[] {
		return [...new Set([...left, ...right])];
	}
	function observationKey(item: Observation) {
		return JSON.stringify(item);
	}

	function buildMerged(source: ScanUnit, survivor: ScanUnit): ScanUnit {
		const count = Math.max(source.shelves.length, survivor.shelves.length);
		const shelves = Array.from({ length: count }, (_, index) => {
			const kept = survivor.shelves[index];
			const incoming = source.shelves[index];
			if (!kept) return incoming;
			if (!incoming) return kept;
			const chosen = mergeChoices[index + 1] === source.node_id ? incoming : kept;
			return {
				...chosen,
				evidence_frames: union(kept.evidence_frames, incoming.evidence_frames),
				manual: kept.manual && incoming.manual,
			};
		});
		const seen = new SvelteSet<string>();
		const observations = [...survivor.observations, ...source.observations].filter((item) => {
			const key = observationKey(item);
			if (seen.has(key)) return false;
			seen.add(key);
			return true;
		});
		return {
			...survivor,
			shelves,
			shelf_count: shelves.length,
			observations,
			needs_review: survivor.needs_review || source.needs_review,
		};
	}

	function requestMerge() {
		const source = proposal.units.find((unit) => unit.node_id === mergeSource);
		const survivor = proposal.units.find((unit) => unit.node_id === mergeSurvivor);
		if (!source || !survivor || source.node_id === survivor.node_id) return;
		const conflicts = source.shelves.filter(
			(shelf, index) =>
				shelf.user_named &&
				survivor.shelves[index]?.user_named &&
				survivor.shelves[index].label !== shelf.label
		);
		if (conflicts.some((shelf) => !mergeChoices[shelf.number])) return;
		const merged = buildMerged(source, survivor);
		pending = {
			title: 'Merge storage units?',
			message: `Preview: keep “${survivor.name}”, remove “${source.name}”, and align ${merged.shelves.length} shelves bottom-to-top. Evidence from both units will be combined.`,
			label: 'Merge units',
			apply: () => {
				emit(
					proposal.units
						.filter((unit) => unit.node_id !== source.node_id)
						.map((unit) => (unit.node_id === survivor.node_id ? merged : unit))
				);
				mergeSource = null;
				mergeSurvivor = null;
			},
		};
	}

	function finishPending() {
		const action = pending?.apply;
		pending = null;
		action?.();
	}
</script>

<div class="space-y-4">
	{#if proposal.needs_review || proposal.review_reasons.length}
		<div class="rounded-xl border border-warning-500/40 bg-warning-500/10 p-4" role="alert">
			<p class="font-semibold text-warning-300">Review needed</p>
			{#each proposal.review_reasons as reason, index (index)}<p
					class="mt-1 text-body-sm text-warning-200"
				>
					• {reason}
				</p>{/each}
		</div>
	{/if}

	<Card padding="md">
		<label
			class="block text-caption font-medium uppercase tracking-wide text-neutral-400"
			for="root-name">Root location</label
		>
		<input
			id="root-name"
			class="mt-2 min-h-touch w-full rounded-xl border border-neutral-700 bg-neutral-950 px-3 text-body text-neutral-100 focus:border-primary-500 focus:outline-none"
			value={proposal.root_name}
			oninput={(event) => renameRoot(event.currentTarget.value)}
		/>
		<div class="mt-4 space-y-4 border-l-2 border-neutral-700 pl-3">
			{#each proposal.units as unit (unit.node_id)}
				<Card padding="sm">
					<div class="flex items-start gap-2">
						<input
							aria-label="Unit name"
							class="min-h-touch min-w-0 flex-1 rounded-lg border border-neutral-700 bg-neutral-950 px-3 text-body text-neutral-100"
							value={unit.name}
							oninput={(event) => renameUnit(unit.node_id, event.currentTarget.value)}
						/>
						<Button size="sm" variant="ghost" onclick={() => startMerge(unit)}>Merge</Button>
						<Button size="sm" variant="danger" onclick={() => confirmDeleteUnit(unit)}
							>Delete</Button
						>
					</div>
					{#if unit.manual}<span
							class="mt-2 inline-flex rounded-full bg-primary-500/15 px-2 py-1 text-caption text-primary-300"
							>Manual</span
						>{/if}
					{#if unit.needs_review}<span
							class="ml-2 mt-2 inline-flex rounded-full bg-warning-500/15 px-2 py-1 text-caption font-semibold text-warning-300"
							>Needs review</span
						>{/if}
					<div class="mt-2 flex flex-wrap gap-1">
						{#each union( [], unit.observations.map((item) => item.frame_id) ) as frame (frame)}<span
								class="rounded-full bg-neutral-800 px-2 py-1 text-caption text-neutral-300"
								>{frame}</span
							>{/each}
						{#each union( [], unit.observations.flatMap((item) => item.identity_anchors) ) as anchor (anchor)}<span
								class="rounded-full border border-neutral-700 px-2 py-1 text-caption text-neutral-400"
								>Anchor: {anchor}</span
							>{/each}
						{#each union( [], unit.observations.map((item) => item.visibility) ) as visibility (visibility)}<span
								class="rounded-full bg-neutral-800 px-2 py-1 text-caption text-neutral-300"
								>{visibility}</span
							>{/each}
					</div>
					<div class="mt-3 flex items-center justify-between rounded-xl bg-neutral-800 p-2">
						<span class="text-body-sm text-neutral-300">{unit.shelf_count} shelves</span>
						<div class="flex gap-2">
							<Button
								size="sm"
								variant="secondary"
								disabled={unit.shelves.length === 0}
								onclick={() => decrease(unit)}>−</Button
							><Button size="sm" variant="secondary" onclick={() => increase(unit)}>+</Button>
						</div>
					</div>
					<div class="mt-3 space-y-2 border-l-2 border-neutral-700 pl-3">
						{#each unit.shelves as shelf (shelf.node_id)}
							<div class="rounded-xl border border-neutral-800 bg-neutral-950/50 p-2">
								<div class="flex gap-2">
									<input
										aria-label="Shelf name"
										class="min-h-touch min-w-0 flex-1 rounded-lg border border-neutral-700 bg-neutral-900 px-3 text-body-sm text-neutral-100"
										value={shelf.label}
										oninput={(event) =>
											renameShelf(unit.node_id, shelf.node_id, event.currentTarget.value)}
									/><Button
										size="sm"
										variant="ghost"
										onclick={() => confirmDeleteShelf(unit, shelf)}>Delete</Button
									>
								</div>
								<div class="mt-2 flex flex-wrap gap-1">
									{#each shelf.evidence_frames as frame (frame)}<span
											class="rounded-full bg-neutral-800 px-2 py-1 text-caption text-neutral-300"
											>{frame}</span
										>{/each}
									<span class="rounded-full bg-neutral-800 px-2 py-1 text-caption text-neutral-300"
										>{shelf.visibility}</span
									><span class="rounded-full bg-neutral-800 px-2 py-1 text-caption text-neutral-300"
										>{shelf.confidence} confidence</span
									>
									{#if shelf.manual}<span
											class="rounded-full bg-primary-500/15 px-2 py-1 text-caption text-primary-300"
											>Manual</span
										>{/if}
								</div>
							</div>
						{/each}
						<Button size="sm" variant="secondary" onclick={() => addShelf(unit)}>Add shelf</Button>
					</div>
				</Card>
			{/each}
			<Button variant="secondary" full onclick={addUnit}>Add storage unit</Button>
		</div>
	</Card>

	{#if mergeSource}
		{@const source = proposal.units.find((unit) => unit.node_id === mergeSource)}
		<Card padding="md">
			<h3 class="text-h3 text-neutral-100">Merge {source?.name}</h3>
			<label class="mt-3 block text-body-sm text-neutral-300" for="merge-survivor"
				>Unit to keep</label
			>
			<select
				id="merge-survivor"
				class="mt-1 min-h-touch w-full rounded-xl border border-neutral-700 bg-neutral-900 px-3 text-neutral-100"
				bind:value={mergeSurvivor}
			>
				{#each proposal.units.filter((unit) => unit.node_id !== mergeSource) as unit (unit.node_id)}<option
						value={unit.node_id}>{unit.name}</option
					>{/each}
			</select>
			{@const survivor = proposal.units.find((unit) => unit.node_id === mergeSurvivor)}
			{#if source && survivor}
				{#each source.shelves.filter((shelf, index) => shelf.user_named && survivor.shelves[index]?.user_named && survivor.shelves[index].label !== shelf.label) as shelf (shelf.node_id)}
					<label class="mt-3 block text-body-sm text-warning-300"
						>Shelf {shelf.number} label conflict
						<select
							class="mt-1 min-h-touch w-full rounded-xl border border-warning-500/50 bg-neutral-900 px-3 text-neutral-100"
							value={mergeChoices[shelf.number] ?? ''}
							onchange={(event) =>
								(mergeChoices = { ...mergeChoices, [shelf.number]: event.currentTarget.value })}
						>
							<option value="" disabled>Choose a label</option><option value={survivor.node_id}
								>{survivor.shelves[shelf.number - 1].label}</option
							><option value={source.node_id}>{shelf.label}</option>
						</select>
					</label>
				{/each}
			{/if}
			<div class="mt-4 flex gap-2">
				<Button variant="secondary" full onclick={() => (mergeSource = null)}>Cancel</Button><Button
					full
					disabled={!mergeSurvivor}
					onclick={requestMerge}>Preview merge</Button
				>
			</div>
		</Card>
	{/if}
</div>

<ConfirmDialog
	open={pending !== null}
	title={pending?.title ?? ''}
	message={pending?.message ?? ''}
	confirmLabel={pending?.label ?? 'Confirm'}
	onConfirm={finishPending}
	onCancel={() => (pending = null)}
/>
