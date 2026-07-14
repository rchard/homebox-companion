import { browser } from '$app/environment';

const STORAGE_KEY = 'homebox-companion.scan-locations.job-id';

class ScanLocationsStore {
	jobId = $state<string | null>(browser ? localStorage.getItem(STORAGE_KEY) : null);

	setJobId(jobId: string | null) {
		this.jobId = jobId;
		if (!browser) return;
		if (jobId) localStorage.setItem(STORAGE_KEY, jobId);
		else localStorage.removeItem(STORAGE_KEY);
	}
}

export const scanLocationsStore = new ScanLocationsStore();
