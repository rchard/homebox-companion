<script lang="ts">
	import { createUuidV4 } from '$lib/utils/uuid';
	import { applyRouteGuard } from '$lib/utils/routeGuard';
	import { onDestroy, onMount } from 'svelte';
	import { ApiError } from '$lib/api/client';
	import { scanLocations } from '$lib/api/scanLocations';
	import { scanLocationsStore } from '$lib/stores/scanLocations.svelte';
	import { showToast } from '$lib/stores/ui.svelte';
	import type {
		CommitOutcome,
		Conflict,
		ConflictResolution,
		ResolvedPlan,
		ScanProposal,
		StagedPhoto,
	} from '$lib/types/scanLocations';
	import AppContainer from '$lib/components/AppContainer.svelte';
	import Button from '$lib/components/Button.svelte';
	import Card from '$lib/components/Card.svelte';
	import Loader from '$lib/components/Loader.svelte';
	import StepIndicator from '$lib/components/StepIndicator.svelte';
	import UploadStep from '$lib/components/scan/UploadStep.svelte';
	import RootParentStep from '$lib/components/scan/RootParentStep.svelte';
	import TreeEditor from '$lib/components/scan/TreeEditor.svelte';
	import DryRunPlan from '$lib/components/scan/DryRunPlan.svelte';
	import CommitResults from '$lib/components/scan/CommitResults.svelte';
	import ReconciliationPanel from '$lib/components/scan/ReconciliationPanel.svelte';

	const fixtureSample = {
		root: 'ignored-by-server',
		needs_review: false,
		review_reasons: [],
		units: [
			{
				id: 'ShelfStor1',
				order: 1,
				shelf_count: 2,
				needs_review: false,
				observations: [
					{
						frame_id: 'frame_001',
						bbox_norm: [0.1, 0.2, 0.45, 0.9],
						identity_anchors: ['orange uprights'],
						visibility: 'full',
					},
				],
				shelves: [
					{
						number: 1,
						label: 'Shelf 1',
						evidence_frames: ['frame_001'],
						visibility: 'clear',
						confidence: 'high',
					},
					{
						number: 2,
						label: 'Shelf 2',
						evidence_frames: ['frame_001'],
						visibility: 'partial',
						confidence: 'medium',
					},
				],
			},
			{
				id: 'ShelfStor2',
				order: 2,
				shelf_count: 3,
				needs_review: true,
				observations: [
					{
						frame_id: 'frame_002',
						bbox_norm: [0.5, 0.2, 0.95, 0.9],
						identity_anchors: ['grey steel frame'],
						visibility: 'partial',
					},
				],
				shelves: [
					{
						number: 1,
						label: 'Shelf 1',
						evidence_frames: ['frame_002'],
						visibility: 'clear',
						confidence: 'high',
					},
					{
						number: 2,
						label: 'Shelf 2',
						evidence_frames: ['frame_002'],
						visibility: 'uncertain',
						confidence: 'low',
					},
					{
						number: 3,
						label: 'Shelf 3',
						evidence_frames: ['frame_002'],
						visibility: 'clear',
						confidence: 'high',
					},
				],
			},
		],
	};

	let step = $state(1);
	let photos = $state<StagedPhoto[]>([]);
	let rootName = $state('');
	let parentEntityId = $state<string | null>(null);
	let fixtureResponse = $state(JSON.stringify(fixtureSample, null, 2));
	let jobId = $state<string | null>(null);
	let proposal = $state<ScanProposal | null>(null);
	let plan = $state<ResolvedPlan | null>(null);
	let planSummary = $state('');
	let outcome = $state<CommitOutcome | null>(null);
	let conflicts = $state<Conflict[]>([]);
	let violations = $state<string[]>([]);
	let busy = $state(false);
	let analyzing = $state(false);
	let fixtureExpanded = $state(false);
	let analysisStatusIndex = $state(0);
	let analysisError = $state<string[]>([]);
	let restoring = $state(false);
	let commitKey = $state<string | null>(null);
	const stepLabels = ['Photos', 'Destination', 'Review', 'Plan', 'Done'];
	const analysisStatuses = [
		'Reading frames…',
		'Reconciling units across overlapping photos…',
		'Counting shelves…',
	];
	let analysisStatusTimer: ReturnType<typeof setInterval> | undefined;
	let retryInputs = $state<{
		rootName: string;
		parentEntityId: string | null;
		files: File[];
		fixtureResponse?: string;
	} | null>(null);

	function releasePreviews() {
		for (const photo of photos) URL.revokeObjectURL(photo.previewUrl);
	}

	onDestroy(() => {
		clearInterval(analysisStatusTimer);
		releasePreviews();
	});

	onMount(async () => {
		if (!applyRouteGuard({}) || !scanLocationsStore.jobId) return;
		restoring = true;
		try {
			const job = await scanLocations.getJob(scanLocationsStore.jobId);
			jobId = job.job_id;
			proposal = job.proposal;
			rootName = job.proposal.root_name;
			parentEntityId = job.proposal.parent_entity_id;
			plan = job.plan;
			if (job.state === 'done') {
				outcome = {
					job_id: job.job_id,
					state: 'done',
					results: [],
					conflicts: [],
					verified_by_readback: true,
					error: null,
				};
				step = 5;
			} else if (job.plan) step = 4;
			else step = 3;
		} catch (error) {
			handleError(error, 'Could not restore the previous scan.');
		} finally {
			restoring = false;
		}
	});

	function scanErrorDetail(data: unknown) {
		return data && typeof data === 'object' && 'detail' in data ? data.detail : data;
	}

	function extractViolations(data: unknown): string[] {
		const detail = scanErrorDetail(data);
		const value =
			detail && typeof detail === 'object' && 'violations' in detail ? detail.violations : detail;
		if (Array.isArray(value))
			return value.map((item) => (typeof item === 'string' ? item : JSON.stringify(item)));
		return typeof value === 'string' ? [value] : [];
	}

	function extractConflicts(data: unknown): Conflict[] {
		const detail = scanErrorDetail(data);
		if (!detail || typeof detail !== 'object' || !('conflicts' in detail)) return [];
		return Array.isArray(detail.conflicts) ? detail.conflicts : [];
	}

	function handleError(error: unknown, fallback: string) {
		if (error instanceof ApiError) {
			if (error.status === 422) {
				violations = extractViolations(error.data);
				if (!violations.length) violations = [error.message];
				return;
			}
			if (error.status === 409) {
				conflicts = extractConflicts(error.data);
				if (!conflicts.length)
					showToast(error.message || 'The location tree changed. Review and try again.', 'warning');
				return;
			}
			if (error.status === 403 || error.status === 404) {
				showToast(
					error.status === 403
						? 'This scan is no longer available to this account.'
						: 'This scan could not be found.',
					'error'
				);
				startOver();
				return;
			}
		}
		showToast(error instanceof Error ? error.message : fallback, 'error');
	}

	function startOver() {
		releasePreviews();
		photos = [];
		retryInputs = null;
		analysisError = [];
		rootName = '';
		parentEntityId = null;
		planSummary = '';
		fixtureExpanded = false;
		scanLocationsStore.setJobId(null);
		jobId = null;
		proposal = null;
		plan = null;
		outcome = null;
		conflicts = [];
		violations = [];
		commitKey = null;
		step = 1;
	}

	async function runAnalysis(inputs: {
		rootName: string;
		parentEntityId: string | null;
		files: File[];
		fixtureResponse?: string;
	}) {
		if (busy) return;
		busy = true;
		analyzing = true;
		violations = [];
		analysisError = [];
		analysisStatusIndex = 0;
		clearInterval(analysisStatusTimer);
		analysisStatusTimer = setInterval(() => {
			analysisStatusIndex = (analysisStatusIndex + 1) % analysisStatuses.length;
		}, 5000);
		try {
			const response = inputs.files.length
				? await scanLocations.analyzePhotos(inputs.rootName, inputs.parentEntityId, inputs.files)
				: await scanLocations.analyze(
						inputs.rootName,
						inputs.parentEntityId,
						inputs.fixtureResponse ?? ''
					);
			jobId = response.job_id;
			proposal = response.proposal;
			scanLocationsStore.setJobId(response.job_id);
			step = 3;
			for (const warning of response.warnings) showToast(warning, 'warning');
		} catch (error) {
			if (error instanceof ApiError && error.status === 502) {
				analysisError = extractViolations(error.data);
				if (!analysisError.length)
					analysisError = [
						error.message || 'The photo analysis service could not complete this scan.',
					];
			} else if (error instanceof ApiError) {
				handleError(error, 'Analysis failed.');
			} else {
				// Network-level failures (timeouts, connection drops) belong in the
				// inline retry card, not a transient toast.
				analysisError = [error instanceof Error ? error.message : 'Analysis failed.'];
			}
		} finally {
			clearInterval(analysisStatusTimer);
			analysisStatusTimer = undefined;
			busy = false;
			analyzing = false;
		}
	}

	async function analyze() {
		const normalizedRootName = rootName.trim();
		if (
			!normalizedRootName ||
			normalizedRootName.length > 255 ||
			(!photos.length && !fixtureExpanded)
		)
			return;
		retryInputs = {
			rootName: normalizedRootName,
			parentEntityId,
			files: photos.map((photo) => photo.file),
			fixtureResponse: photos.length ? undefined : fixtureResponse,
		};
		await runAnalysis(retryInputs);
	}

	function editProposal(edited: ScanProposal) {
		proposal = edited;
	}

	async function createDryRun() {
		if (!jobId || !proposal) return;
		busy = true;
		violations = [];
		conflicts = [];
		try {
			const updated = await scanLocations.updateProposal(jobId, proposal);
			proposal = updated.proposal;
			const response = await scanLocations.dryRun(jobId);
			plan = response;
			planSummary = response.summary;
			commitKey = null;
			step = 4;
		} catch (error) {
			handleError(error, 'Could not create the dry run.');
		} finally {
			busy = false;
		}
	}

	async function commit() {
		if (!jobId || !plan || busy) return;
		busy = true;
		conflicts = [];
		commitKey ??= createUuidV4();
		try {
			outcome = await scanLocations.commit(jobId, plan.revision, commitKey);
			if (outcome.conflicts.length) conflicts = outcome.conflicts;
			else step = 5;
		} catch (error) {
			handleError(error, 'Commit failed.');
		} finally {
			busy = false;
		}
	}

	function requestResume() {
		conflicts = outcome?.conflicts ?? [];
		if (!conflicts.length) showToast('There are no unresolved conflicts to resume.', 'info');
	}

	async function resume(resolutions: ConflictResolution[]) {
		if (!jobId || busy) return;
		busy = true;
		try {
			outcome = await scanLocations.resume(jobId, resolutions);
			conflicts = outcome.conflicts;
			if (!conflicts.length) step = 5;
		} catch (error) {
			handleError(error, 'Could not resume the commit.');
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head><title>Scan Locations | Homebox Companion</title></svelte:head>

<AppContainer class="px-4 py-6 pb-28">
	<header class="mb-6">
		<p class="text-caption font-semibold uppercase tracking-wider text-primary-400">
			Scan Locations
		</p>
		<h1 class="mt-1 text-h2 font-bold text-neutral-100">Build a location tree from photos</h1>
	</header>

	<StepIndicator currentStep={step} totalSteps={5} />
	<div class="mb-6 grid grid-cols-5 gap-1 text-center text-caption text-neutral-500">
		{#each stepLabels as label, index (label)}<span class:text-primary-400={index + 1 === step}
				>{label}</span
			>{/each}
	</div>

	{#if restoring}
		<Card><div class="py-10"><Loader message="Restoring your scan…" /></div></Card>
	{:else}
		<Card padding="lg">
			{#if step === 1}
				<UploadStep bind:photos maxPhotos={10} />
				<details
					class="mt-6 rounded-xl border border-neutral-700 bg-neutral-950/40 p-3"
					bind:open={fixtureExpanded}
				>
					<summary class="cursor-pointer font-medium text-neutral-300"
						>Developer fixture fallback</summary
					>
					<p class="my-3 text-caption text-neutral-400">
						Fallback only: with no staged photos, expand and edit this fixture to continue using
						fixture analysis.
					</p>
					<textarea
						bind:value={fixtureResponse}
						rows="14"
						spellcheck="false"
						class="w-full rounded-lg border border-neutral-700 bg-neutral-950 p-3 font-mono text-caption text-neutral-300 outline-none focus:border-primary-500"
					></textarea>
				</details>
				<div class="mt-6">
					<Button
						full
						size="lg"
						disabled={busy || (photos.length === 0 && !fixtureExpanded)}
						onclick={() => (step = 2)}>Continue</Button
					>
				</div>
			{:else if step === 2}
				<RootParentStep bind:rootName bind:parentEntityId />
				{#if analyzing}
					<div class="mt-6 rounded-xl bg-neutral-950/60 p-6" aria-live="polite">
						<Loader message={analysisStatuses[analysisStatusIndex]} />
					</div>
				{/if}
				{#if analysisError.length}
					<div class="mt-6 rounded-xl border border-error-700 bg-error-900/20 p-4" role="alert">
						<p class="font-medium text-error-300">Photo analysis could not be completed.</p>
						<ul class="mt-2 list-disc space-y-1 pl-5 text-body-sm text-error-200">
							{#each analysisError as detail, index (index)}<li>{detail}</li>{/each}
						</ul>
						<div class="mt-4">
							<Button
								variant="secondary"
								disabled={busy || !retryInputs}
								onclick={() => retryInputs && runAnalysis(retryInputs)}>Retry analysis</Button
							>
						</div>
					</div>
				{/if}
				<div class="mt-6 flex gap-3">
					<Button variant="secondary" full disabled={busy} onclick={() => (step = 1)}>Back</Button
					><Button
						full
						loading={busy}
						disabled={busy ||
							!rootName.trim() ||
							rootName.length > 255 ||
							(!photos.length && !fixtureExpanded)}
						onclick={analyze}>Analyze</Button
					>
				</div>
			{:else if step === 3 && proposal}
				<TreeEditor {proposal} onchange={editProposal} />
				<div class="mt-6">
					<Button full size="lg" loading={busy} onclick={createDryRun}>Create dry run</Button>
				</div>
			{:else if step === 4 && plan}
				<DryRunPlan {plan} summary={planSummary} oncommit={commit} />
			{:else if step === 5 && outcome}
				<CommitResults {outcome} onresume={requestResume} />
				<div class="mt-6">
					<Button variant="secondary" full onclick={startOver}>Start another scan</Button>
				</div>
			{/if}

			{#if busy && step >= 3}
				<div class="mt-6 rounded-xl bg-neutral-950/60 p-6">
					<Loader
						message={step === 3
							? 'Preparing exact creation plan…'
							: step === 4
								? 'Creating and verifying locations…'
								: 'Resuming commit…'}
					/>
				</div>
			{/if}
			{#if violations.length}
				<div class="mt-6 rounded-xl border border-error-700 bg-error-900/20 p-4" role="alert">
					<p class="font-medium text-error-300">Please fix these issues:</p>
					<ul class="mt-2 list-disc space-y-1 pl-5 text-body-sm text-error-200">
						{#each violations as violation, index (index)}<li>{violation}</li>{/each}
					</ul>
				</div>
			{/if}
			{#if conflicts.length}
				<div class="mt-6"><ReconciliationPanel {conflicts} onresolve={resume} /></div>
			{/if}
		</Card>
	{/if}
</AppContainer>
