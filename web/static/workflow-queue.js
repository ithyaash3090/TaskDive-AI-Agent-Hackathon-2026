// Tab-local sample runner. Replace this producer when Studio gets a runtime adapter.
export const modes = {
  read: { title: "Read invoice total", steps: 1 },
  draft: { title: "Draft reminder", steps: 2 },
  send: { title: "Send reminder", steps: 3 },
};

export function messageError(text) {
  if (!text.trim() || text.length > 500) return "Enter a message of up to 500 characters.";
  if (/[@<>]|[\p{Cf}\p{Cs}]|[\u0000-\u0009\u000b-\u001f]|(?:\d[ .()+-]*){7}/u.test(text)) {
    return "Use sample text only. Remove addresses, numbers and special formatting.";
  }
  const token = "[INVOICE_ID_1]";
  if (!text.includes(token) || /[\[\]]/.test(text.replace(token, ""))) {
    return "Keep exactly one [INVOICE_ID_1] token in the message.";
  }
  return "";
}

export class SampleQueue {
  runs = [];
  history = [];
  #next = 1;
  #timer;
  #notify;

  constructor(notify) {
    this.#notify = notify;
  }

  get full() { return this.runs.length >= 8; }

  enqueue(mode, message) {
    if (this.full || !Object.hasOwn(modes, mode)) return;
    if (mode !== "read" && messageError(message)) return;
    const job = {
      id: "SIM-" + String(this.#next++).padStart(2, "0"),
      mode, title: modes[mode].title, message: mode === "read" ? "" : message,
      state: "Queued", step: 0, review: null,
    };
    this.runs.push(job);
    if (this.runs.length === 1) this.#start(job);
    this.#notify(job.id + " added. " + job.state);
  }

  #start(job) {
    job.state = "Reading invoice";
    job.step = 1;
    this.#schedule(job);
  }

  #schedule(job) {
    this.#timer = setTimeout(() => {
      if (this.runs[0] !== job || job.review) return;
      if (job.step === modes[job.mode].steps) {
        this.#finish(job, "Completed");
        return;
      }
      job.step++;
      if (job.step === 3) {
        this.#review(job, 1);
        return;
      }
      job.state = "Preparing draft";
      this.#schedule(job);
      this.#notify(job.id + " " + job.state);
    }, 1100);
  }

  #review(job, revision) {
    job.state = "Needs approval";
    job.review = Object.freeze({
      id: job.id, revision, target: "Mail / Send", recipient: "[EMAIL_1]", payload: job.message,
    });
    this.#notify(job.id + " needs approval. Version " + revision);
  }

  decide(review, decision, text) {
    const job = this.runs[0];
    // Only the exact object rendered in the card can resolve this checkpoint.
    if (!review || job?.review !== review) return;
    if (decision === "abort") {
      this.#finish(job, "Aborted");
    } else if (decision === "edit") {
      if (text === review.payload || messageError(text)) return;
      job.message = text;
      this.#review(job, review.revision + 1);
    } else if (decision === "approve") {
      job.review = null;
      job.state = "Verifying";
      this.#schedule(job);
      this.#notify(job.id + " approved. Verifying simulation.");
    }
  }

  cancel(id) {
    const job = this.runs.find(item => item.id === id);
    if (job && !job.review) this.#finish(job, "Canceled");
  }

  #finish(job, state) {
    const index = this.runs.indexOf(job);
    this.runs.splice(index, 1);
    if (index === 0) {
      clearTimeout(this.#timer);
      if (this.runs.length) this.#start(this.runs[0]);
    }
    const { id, mode, title } = job;
    const result = { id, mode, title, state };
    if (state === "Completed") {
      result.detail = { read: "$1,240.00", draft: "Draft prepared", send: "Send simulated" }[mode];
    }
    this.history = [result, ...this.history.slice(0, 4)];
    this.#notify(id + " " + state);
  }

  clearHistory() {
    this.history = [];
    this.#notify("Recent runs cleared.");
  }
}
