import { request } from "./http.js";

export const api = {
  config: () => request("/workbench"),
  login: data => request("/auth/login", {method: "POST", data}),
  cases: () => request("/cases"),
  createCase: data => request("/cases", {method: "POST", data}),
  runs: () => request("/runs"),
  run: (id, signal) => request(`/runs/${id}`, {signal}),
  enqueue: (id, data) => request(`/cases/${id}/runs`, {method: "POST", data}),
  review: id => request(`/runs/${id}/review`),
  submitReview: (id, data) => request(`/runs/${id}/review`, {method: "POST", data}),
  export: id => request(`/runs/${id}/export`, {raw: true}),
  audit: () => request("/audit", {signal: AbortSignal.timeout(5000)}),
  receiveReports: (batch, data) => request(`/batches/${encodeURIComponent(batch)}/reports`, {method: "POST", data}),
  reportBatch: (batch, end) => request(`/batches/${encodeURIComponent(batch)}${end ? `?end=${encodeURIComponent(end)}` : ""}`),
  issueHandoff: (batch, end) => request(`/supplier-reports/${encodeURIComponent(batch)}/issue?end=${encodeURIComponent(end)}`, {method: "POST", data: {}}),
};
