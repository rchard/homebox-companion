/**
 * Scan Locations API endpoints (see server/api/scan_locations.py).
 */

import { request, requestFormData } from './client';
import type {
	AnalyzeResponse,
	CommitOutcome,
	ConflictResolution,
	DryRunResponse,
	JobResponse,
	ScanProposal,
} from '../types/scanLocations';

export const scanLocations = {
	/** M1/M2 fixture-mode analyze; the multipart image path lands in M3. */
	analyze: (rootName: string, parentEntityId: string | null, fixtureResponse: string) =>
		request<AnalyzeResponse>('/scan-locations/analyze', {
			method: 'POST',
			body: JSON.stringify({
				root_name: rootName,
				parent_entity_id: parentEntityId,
				fixture_response: fixtureResponse,
			}),
		}),

	/** M3 live analyze: ordered photos are appended as files[] in pan order. */
	analyzePhotos: (rootName: string, parentEntityId: string | null, photos: File[]) => {
		const formData = new FormData();
		formData.append('root_name', rootName);
		if (parentEntityId) formData.append('parent_entity_id', parentEntityId);
		for (const photo of photos) formData.append('files', photo, photo.name);
		// Live vision on a multi-photo batch legitimately takes minutes; outlast
		// the proxy's own 300s budget rather than racing it.
		return requestFormData<AnalyzeResponse>('/scan-locations/analyze-photos', formData, {
			timeout: 480000,
			errorMessage: 'Photo analysis failed',
		});
	},

	getJob: (jobId: string) => request<JobResponse>(`/scan-locations/jobs/${jobId}`),

	updateProposal: (jobId: string, proposal: ScanProposal) =>
		request<JobResponse>(`/scan-locations/jobs/${jobId}/proposal`, {
			method: 'PUT',
			body: JSON.stringify(proposal),
		}),

	dryRun: (jobId: string) =>
		request<DryRunResponse>(`/scan-locations/jobs/${jobId}/dry-run`, { method: 'POST' }),

	commit: (jobId: string, revision: string, idempotencyKey: string) =>
		request<CommitOutcome>(`/scan-locations/jobs/${jobId}/commit`, {
			method: 'POST',
			body: JSON.stringify({ revision, idempotency_key: idempotencyKey }),
		}),

	resume: (jobId: string, resolutions: ConflictResolution[]) =>
		request<CommitOutcome>(`/scan-locations/jobs/${jobId}/resume`, {
			method: 'POST',
			body: JSON.stringify({ resolutions }),
		}),
};
