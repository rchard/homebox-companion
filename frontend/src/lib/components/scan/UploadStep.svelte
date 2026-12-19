<script lang="ts">
	import { createUuidV4 } from '$lib/utils/uuid';
	/**
	 * Step 1: stage photos in pan order (drag to reorder).
	 */
	import type { StagedPhoto } from '$lib/types/scanLocations';
	import ArrowDown from '@lucide/svelte/icons/arrow-down';
	import ArrowUp from '@lucide/svelte/icons/arrow-up';
	import GripVertical from '@lucide/svelte/icons/grip-vertical';
	import ImagePlus from '@lucide/svelte/icons/image-plus';
	import Trash2 from '@lucide/svelte/icons/trash-2';

	let {
		photos = $bindable([] as StagedPhoto[]),
		maxPhotos = 10,
	}: { photos?: StagedPhoto[]; maxPhotos?: number } = $props();

	let input: HTMLInputElement;
	let draggedId = $state<string | null>(null);
	let totalSize = $derived(photos.reduce((sum, photo) => sum + photo.file.size, 0));

	function formatSize(bytes: number): string {
		if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
		return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
	}

	function renumber(items: StagedPhoto[]): StagedPhoto[] {
		return items.map((photo, index) => ({ ...photo, order: index + 1 }));
	}

	function addFiles(event: Event) {
		const target = event.currentTarget as HTMLInputElement;
		const available = Math.max(0, maxPhotos - photos.length);
		const files = Array.from(target.files ?? []).filter(
			(file) => file.type.startsWith('image/') || /\.(?:heic|heif)$/i.test(file.name)
		);
		const additions = files.slice(0, available).map((file, index) => {
			const previewUrl = URL.createObjectURL(file);
			return { id: createUuidV4(), file, previewUrl, order: photos.length + index + 1 };
		});
		photos = [...photos, ...additions];
		target.value = '';
	}

	function removePhoto(photo: StagedPhoto) {
		URL.revokeObjectURL(photo.previewUrl);
		photos = renumber(photos.filter((candidate) => candidate.id !== photo.id));
	}

	function move(index: number, offset: number) {
		const destination = index + offset;
		if (destination < 0 || destination >= photos.length) return;
		const reordered = [...photos];
		[reordered[index], reordered[destination]] = [reordered[destination], reordered[index]];
		photos = renumber(reordered);
	}

	function drop(targetId: string) {
		if (!draggedId || draggedId === targetId) return;
		const source = photos.findIndex((photo) => photo.id === draggedId);
		const destination = photos.findIndex((photo) => photo.id === targetId);
		if (source < 0 || destination < 0) return;
		const reordered = [...photos];
		const [dragged] = reordered.splice(source, 1);
		reordered.splice(destination, 0, dragged);
		photos = renumber(reordered);
		draggedId = null;
	}
</script>

<section class="space-y-4">
	<div>
		<h2 class="text-h3 font-semibold text-neutral-100">Add your pan photos</h2>
		<p class="mt-1 text-body-sm text-neutral-400">
			Arrange them left to right in the order they were taken. Photo order is explicit and never
			read from EXIF.
		</p>
	</div>

	<input
		bind:this={input}
		class="sr-only"
		type="file"
		accept="image/*,.heic,.heif"
		multiple
		onchange={addFiles}
	/>
	<button
		type="button"
		onclick={() => input.click()}
		disabled={photos.length >= maxPhotos}
		class="flex min-h-touch w-full items-center justify-center gap-2 rounded-2xl border border-dashed border-primary-600 bg-primary-900/20 px-4 py-6 text-primary-400 transition hover:bg-primary-900/40 disabled:border-neutral-700 disabled:text-neutral-500"
	>
		<ImagePlus size={22} />
		<span class="font-medium">Choose photos ({photos.length}/{maxPhotos})</span>
	</button>

	<p class="rounded-xl bg-neutral-800 px-3 py-2 text-caption text-neutral-300">
		HEIC, JPEG, and PNG are accepted. Photos stay on this device until you choose Analyze, then the
		server analyzes them and converts HEIC as needed.
	</p>

	{#if photos.length > 0}
		<ol class="space-y-3" aria-label="Photos in pan order">
			{#each photos as photo, index (photo.id)}
				<li
					draggable="true"
					ondragstart={() => (draggedId = photo.id)}
					ondragend={() => (draggedId = null)}
					ondragover={(event) => event.preventDefault()}
					ondrop={() => drop(photo.id)}
					class="flex items-center gap-3 rounded-2xl border border-neutral-700 bg-neutral-900 p-3"
					class:opacity-50={draggedId === photo.id}
				>
					<GripVertical
						class="shrink-0 cursor-grab text-neutral-500"
						size={20}
						aria-hidden="true"
					/>
					<img
						class="size-16 shrink-0 rounded-lg object-cover"
						src={photo.previewUrl}
						alt={`Pan position ${index + 1}: ${photo.file.name}`}
					/>
					<div class="min-w-0 flex-1">
						<p class="font-medium text-neutral-100">
							{index + 1}. <span class="break-all">{photo.file.name}</span>
						</p>
						<p class="text-caption text-neutral-400">{formatSize(photo.file.size)}</p>
					</div>
					<div class="flex shrink-0 gap-1">
						<button
							type="button"
							class="min-h-touch min-w-touch rounded-lg text-neutral-300 hover:bg-neutral-800 disabled:text-neutral-600"
							aria-label={`Move ${photo.file.name} up`}
							disabled={index === 0}
							onclick={() => move(index, -1)}><ArrowUp class="mx-auto" size={18} /></button
						>
						<button
							type="button"
							class="min-h-touch min-w-touch rounded-lg text-neutral-300 hover:bg-neutral-800 disabled:text-neutral-600"
							aria-label={`Move ${photo.file.name} down`}
							disabled={index === photos.length - 1}
							onclick={() => move(index, 1)}><ArrowDown class="mx-auto" size={18} /></button
						>
						<button
							type="button"
							class="min-h-touch min-w-touch rounded-lg text-error-400 hover:bg-error-900/30"
							aria-label={`Remove ${photo.file.name}`}
							onclick={() => removePhoto(photo)}><Trash2 class="mx-auto" size={18} /></button
						>
					</div>
				</li>
			{/each}
		</ol>
		<p class="text-body-sm text-neutral-300">Total staged size: {formatSize(totalSize)}</p>
		{#if totalSize > 30 * 1024 * 1024}
			<p
				class="rounded-xl border border-warning-700 bg-warning-900/20 px-3 py-2 text-body-sm text-warning-300"
				role="status"
			>
				This upload is over 30 MB and may take longer to analyze.
			</p>
		{/if}
	{/if}
</section>
