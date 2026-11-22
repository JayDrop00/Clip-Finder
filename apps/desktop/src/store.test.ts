import { describe, expect, it } from "vitest";
import { useStore } from "./store";
import type { Job } from "./api";

describe("job store", () => {
  it("updates a job by id without duplicating it", () => {
    const job = { id: "job-1", state: "queued" } as Job;
    useStore.getState().setJobs([job]);
    useStore.getState().updateJob({ ...job, state: "completed" });
    expect(useStore.getState().jobs).toHaveLength(1);
    expect(useStore.getState().jobs[0]?.state).toBe("completed");
    useStore.getState().setJobs([]);
  });
});
