import { test, expect } from './fixtures/test';
import { json } from './fixtures/api';
import { uploadPhoto } from './helpers/scan';

test('scans locations from a photo and retries a vision error without disconnecting Homebox', async ({
	page,
	api,
}) => {
	// On a phone using a local HTTP address, randomUUID is unavailable.
	await page.addInitScript(() => Object.defineProperty(crypto, 'randomUUID', { value: undefined }));
	const proposal = {
		root_name: 'Garage',
		parent_entity_id: 'loc-1',
		units: [],
		needs_review: false,
		review_reasons: [],
	};
	let attempts = 0;
	api.on('POST', '/api/scan-locations/analyze-photos', (request) => {
		expect(request.headers()['x-companion-request']).toBe('1');
		expect(request.headers()['content-type']).toContain('multipart/form-data');
		const body = request.postDataBuffer()?.toString('latin1');
		expect(body).toContain('name="root_name"\r\n\r\nGarage');
		expect(body).toContain('name="parent_entity_id"\r\n\r\nloc-1');
		expect(body).toContain('name="files"; filename="multi_item_single_image.jpg"');
		if (++attempts === 1) return json({ detail: { violations: ['Vision unavailable'] } }, 502);
		return json({ job_id: 'job', proposal, warnings: [] });
	});

	await page.goto('/location');
	await page.getByRole('link', { name: /Scan shelves/ }).click();
	await expect(page).toHaveURL(/\/scan-locations$/);
	await uploadPhoto(page);
	await page.getByRole('button', { name: 'Continue' }).click();
	await page.getByLabel(/Root location name/).fill('Garage');
	await page.getByRole('radio', { name: 'Storage' }).check();
	await page.getByRole('button', { name: 'Analyze' }).click();
	await expect(page.getByText('Vision unavailable')).toBeVisible();
	await page.getByRole('button', { name: 'Retry analysis' }).click();
	await expect(page.getByLabel('Root location', { exact: true })).toHaveValue('Garage');
	await page.getByRole('button', { name: 'Add storage unit' }).click();
	await expect(page.getByLabel('Unit name')).toHaveValue('ShelfStor1');
	expect(attempts).toBe(2);

	const job = '/api/scan-locations/jobs/job';
	api.on('PUT', `${job}/proposal`, (request) => json({ proposal: request.postDataJSON() }));
	api.on('POST', `${job}/dry-run`, () =>
		json({ nodes: [], warnings: [], revision: 'one', summary: 'Create locations' })
	);
	api.on('POST', `${job}/commit`, () =>
		json({ state: 'failed_resumable', results: [], conflicts: [], error: 'Write interrupted' })
	);
	api.on('POST', `${job}/resume`, (request) => {
		expect(request.postDataJSON()).toEqual({ resolutions: [] });
		return json({ state: 'done', results: [], conflicts: [], verified_by_readback: true });
	});
	await page.getByRole('button', { name: 'Create dry run' }).click();
	await page.getByRole('button', { name: 'Confirm and create locations' }).click();
	await expect(page.getByText('Write interrupted')).toBeVisible();
	await page.getByRole('button', { name: 'Resolve & resume' }).click();
	await expect(page.getByText('Locations created')).toBeVisible();
});
