<script lang="ts">
	/**
	 * Step 1: stage photos in pan order (drag to reorder). Files stay
	 * client-side in M2; the multipart upload path lands in M3.
	 * OWNER: worker A (wizard).
	 */
	import type { StagedPhoto } from '$lib/types/scanLocations';

	let {
		photos = $bindable([] as StagedPhoto[]),
		maxPhotos = 10,
	}: { photos?: StagedPhoto[]; maxPhotos?: number } = $props();
</script>

<!-- STUB: implemented by worker A -->
<div data-stub="upload-step">{photos.length} / {maxPhotos}</div>
