/**
 * Scan Locations types — TS mirror of src/homebox_companion/location_scan/models.py
 * and server/schemas/scan_locations.py. These are the binding contracts for the
 * scan-locations UI; keep field names in sync with the backend (snake_case).
 */

export type ObservationVisibility = 'full' | 'partial' | 'occluded';
export type ShelfVisibility = 'clear' | 'partial' | 'uncertain';
export type Confidence = 'high' | 'medium' | 'low';

export interface Observation {
	frame_id: string;
	bbox_norm: [number, number, number, number];
	identity_anchors: string[];
	visibility: ObservationVisibility;
}

export interface ScanShelf {
	node_id: string;
	number: number;
	label: string;
	evidence_frames: string[];
	visibility: ShelfVisibility;
	confidence: Confidence;
	user_named: boolean;
	manual: boolean;
}

export interface ScanUnit {
	node_id: string;
	name: string;
	order: number;
	shelf_count: number;
	observations: Observation[];
	shelves: ScanShelf[];
	needs_review: boolean;
	user_named: boolean;
	manual: boolean;
}

export interface ScanProposal {
	root_name: string;
	parent_entity_id: string | null;
	units: ScanUnit[];
	needs_review: boolean;
	review_reasons: string[];
}

export interface PlanNode {
	node_id: string;
	name: string;
	description: string;
	parent_node_id: string | null;
}

export interface TreeSnapshot {
	parent_entity_id: string | null;
	entries: Record<string, [string, string | null]>;
	fingerprint: string;
}

export interface ResolvedPlan {
	nodes: PlanNode[];
	snapshot: TreeSnapshot;
	revision: string;
	warnings: string[];
}

export type ScanJobState =
	| 'draft'
	| 'reviewed'
	| 'committing'
	| 'done'
	| 'failed_resumable'
	| 'abandoned';

export type ConflictKind = 'name_exists' | 'unjournaled_match' | 'parent_missing' | 'tree_drift';

export interface Conflict {
	kind: ConflictKind;
	node_id: string | null;
	entity_id: string | null;
	detail: string;
}

export type ResolutionAction = 'adopt' | 'rename' | 'skip' | 'cancel';

export interface ConflictResolution {
	node_id: string;
	action: ResolutionAction;
	new_name: string | null;
	adopt_entity_id: string | null;
}

export interface NodeResult {
	node_id: string;
	entity_id: string | null;
	created: boolean;
	skipped: boolean;
	error: string | null;
}

export interface CommitOutcome {
	job_id: string;
	state: ScanJobState;
	results: NodeResult[];
	conflicts: Conflict[];
	verified_by_readback: boolean;
	error: string | null;
}

export interface AnalyzeResponse {
	job_id: string;
	proposal: ScanProposal;
	warnings: string[];
}

export interface JobResponse {
	job_id: string;
	state: ScanJobState;
	proposal: ScanProposal;
	plan: ResolvedPlan | null;
}

/** Flat: the backend's DryRunResponse extends ResolvedPlan with a summary. */
export interface DryRunResponse extends ResolvedPlan {
	summary: string;
}

/** Client-side only: one photo staged for a scan batch (upload path lands in M3). */
export interface StagedPhoto {
	id: string;
	file: File;
	previewUrl: string;
	order: number;
}
