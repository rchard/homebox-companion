/**
 * Scan Locations API endpoints (see server/api/scan_locations.py).
 */

import { request } from './client';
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
