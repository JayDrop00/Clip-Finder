import { create } from "zustand";
import type { Job } from "./api";

type Store = {
  jobs: Job[];
  setJobs: (jobs: Job[]) => void;
  updateJob: (job: Job) => void;
};

export const useStore = create<Store>((set) => ({
  jobs: [],
  setJobs: (jobs) => set({ jobs }),
  updateJob: (job) => set((state) => ({ jobs: [job, ...state.jobs.filter((item) => item.id !== job.id)] })),
}));
