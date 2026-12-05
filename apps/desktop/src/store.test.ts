import { describe, expect, it } from "vitest";
import { useStore } from "./store";
import type { Clip, Job } from "./api";

describe("studio store", () => {
  it("updates a job by id without duplicating it", () => {
    const job = { id: "job-1", state: "queued" } as Job;
    useStore.getState().setJobs([job]);
    useStore.getState().updateJob({ ...job, state: "completed" });
    expect(useStore.getState().jobs).toHaveLength(1);
    expect(useStore.getState().jobs[0]?.state).toBe("completed");
    useStore.getState().setJobs([]);
  });

  it("removes a single job by id", () => {
    useStore.getState().setJobs([{ id: "a" } as Job, { id: "b" } as Job]);
    useStore.getState().removeJob("a");
    expect(useStore.getState().jobs.map((j) => j.id)).toEqual(["b"]);
    useStore.getState().setJobs([]);
  });

  it("upserts clips sorted by hook_score and selects the first clip automatically", () => {
    useStore.getState().setClips([]);
    useStore.getState().setSelectedClipId(null);

    const low = { id: "c-low", campaign_id: "camp-1", title: "Low", hook_score: 72 } as Clip;
    const high = { id: "c-high", campaign_id: "camp-1", title: "High", hook_score: 96 } as Clip;

    useStore.getState().upsertClip(low);
    useStore.getState().upsertClip(high);
    useStore.getState().upsertClip({ ...low, title: "Low Updated" });

    const clips = useStore.getState().clips;
    expect(clips).toHaveLength(2);
    expect(clips[0]?.id).toBe("c-high");
    expect(clips[1]?.title).toBe("Low Updated");
    expect(useStore.getState().selectedClipId).toBe("c-low");
  });
});
