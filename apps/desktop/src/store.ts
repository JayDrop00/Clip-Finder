import { create } from "zustand";
import type { Campaign, Clip, Job } from "./api";

type Store = {
  jobs: Job[];
  campaigns: Campaign[];
  clips: Clip[];
  selectedClipId: string | null;
  setJobs: (jobs: Job[]) => void;
  updateJob: (job: Job) => void;
  removeJob: (jobId: string) => void;
  setCampaigns: (campaigns: Campaign[]) => void;
  upsertCampaign: (campaign: Campaign) => void;
  setClips: (clips: Clip[]) => void;
  upsertClip: (clip: Clip) => void;
  setSelectedClipId: (id: string | null) => void;
};

function sortClips(clips: Clip[]): Clip[] {
  return [...clips].sort((a, b) => b.hook_score - a.hook_score);
}

export const useStore = create<Store>((set) => ({
  jobs: [],
  campaigns: [],
  clips: [],
  selectedClipId: null,
  setJobs: (jobs) => set({ jobs }),
  updateJob: (job) =>
    set((state) => ({
      jobs: [job, ...state.jobs.filter((item) => item.id !== job.id)],
    })),
  setCampaigns: (campaigns) => set({ campaigns }),
  removeJob: (jobId) => set((state) => ({ jobs: state.jobs.filter((item) => item.id !== jobId) })),
  upsertCampaign: (campaign) =>
    set((state) => ({
      campaigns: [campaign, ...state.campaigns.filter((item) => item.id !== campaign.id)],
    })),
  setClips: (clips) =>
    set((state) => {
      const sorted = sortClips(clips);
      const keepSelection =
        state.selectedClipId && sorted.some((item) => item.id === state.selectedClipId);
      return {
        clips: sorted,
        selectedClipId: keepSelection ? state.selectedClipId : (sorted[0]?.id ?? null),
      };
    }),
  upsertClip: (clip) =>
    set((state) => {
      const next = sortClips([clip, ...state.clips.filter((item) => item.id !== clip.id)]);
      return {
        clips: next,
        selectedClipId: state.selectedClipId ?? clip.id,
      };
    }),
  setSelectedClipId: (selectedClipId) => set({ selectedClipId }),
}));
