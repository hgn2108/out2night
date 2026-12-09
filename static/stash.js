// Stash drawer: share a screenshot, link or caption, see the verdict, keep a saved list.
// Self-contained so it can sit on top of any page. Other scripts can read the
// current user with window.Stash.user() and listen for the "stash:changed" event.
(function () {
  const AGE_LABEL = { all_ages: "All ages", "18_plus": "18+", "21_plus": "21+" };
  const CHECK_LABEL = {
    confirmed: "Matches the official listing",
    conflict: "Differs from the official listing",
    not_found: "No official listing found",
    unverified: "Not checked",
  };
  const checks = {};  // event id -> latest critic result, kept for this page visit

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function user() {
    let name = localStorage.getItem("o2n_user");
    if (!name) {
      name = "guest-" + Math.random().toString(36).slice(2, 8);
      localStorage.setItem("o2n_user", name);
    }
    return name;
  }
  function youngestAge() { return localStorage.getItem("o2n_youngest") || ""; }

  async function api(path, options = {}) {
    options.headers = Object.assign({ "X-User": user() }, options.headers || {});
    const res = await fetch(path, options);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Something went wrong.");
    return data;
  }
  function withAge(path) {
    const age = youngestAge();
    return age ? `${path}?youngest_age=${encodeURIComponent(age)}` : path;
  }

  // ----- layout -----
  const toggle = el("button");
  toggle.id = "stash-toggle";
  toggle.append("Stash", el("span", "count", "0"));
  const panel = el("aside");
  panel.id = "stash";

  const head = el("div", "head");
  const close = el("button", "plain", "Close");
  head.append(el("h2", "", "Your stash"), close);
  const sub = el("p", "sub", "Share a screenshot, flyer, link or caption of something you want to do. " +
    "It gets read into an event and checked against your group.");

  const who = el("div", "who");
  const nameBox = el("div"), ageBox = el("div");
  const nameInput = el("input"), ageInput = el("input");
  nameInput.value = user();
  ageInput.type = "number"; ageInput.min = "13"; ageInput.max = "99"; ageInput.placeholder = "e.g. 20";
  ageInput.value = youngestAge();
  nameBox.append(el("label", "", "Your handle (keeps your stash)"), nameInput);
  ageBox.append(el("label", "", "Youngest age"), ageInput);
  who.append(nameBox, ageBox);
  const tasteLine = el("p", "tastes");

  // Who's coming and where from, one per line ("Ana: Astoria"). Plans show each trip.
  const crew = el("div", "crew");
  const crewInput = el("textarea");
  crewInput.rows = 2;
  crewInput.placeholder = "Ana: Astoria\nBen: 110th and Broadway";
  crew.append(el("label", "", "Who's coming and where from (optional)"), crewInput);
  const parseCrew = () => crewInput.value.split("\n").map((line) => {
    const [name, ...rest] = line.split(":");
    return rest.length ? { name: name.trim(), start: rest.join(":").trim() } : { name: "", start: line.trim() };
  }).filter((f) => f.start).slice(0, 8);

  const drop = el("div", "drop");
  drop.append(el("strong", "", "Drop a screenshot or flyer"), el("span", "", "or click to choose, or paste an image"));
  const fileInput = el("input");
  fileInput.type = "file"; fileInput.accept = "image/*"; fileInput.hidden = true;

  // Real posts saved from Instagram, Dec 17-19 plus a few that test the guards.
  const EXAMPLES = [
    ["nervous-records", "Dec 17, 21+"],
    ["westwood", "Dec 17, midnight"],
    ["sleigh", "Dec 17, SOB's"],
    ["young-money", "Dec 18, an ad"],
    ["friendsmas", "Dec 19"],
    ["kpopsound", "Not in NYC"],
    ["literary-cafe", "Old post"],
    ["covers-4-lovers", "Jan 31"],
  ];
  const examples = el("div", "examples");
  const strip = el("div", "strip");
  for (const [name, hint] of EXAMPLES) {
    const b = el("button", "example");
    const img = el("img");
    img.src = `/static/examples/${name}.jpg`; img.alt = hint; img.loading = "lazy";
    b.append(img, el("span", "", hint));
    b.onclick = async () => {
      const blob = await (await fetch(img.src)).blob();
      shareFile(new File([blob], `${name}.jpg`, { type: "image/jpeg" }));
    };
    strip.append(b);
  }
  examples.append(el("label", "", "No screenshot handy? Try one of these"), strip);

  const paste = el("div", "paste");
  const textInput = el("textarea");
  textInput.placeholder = "Or paste a link or caption";
  const addButton = el("button", "primary", "Add");
  paste.append(textInput, addButton);

  const notice = el("div");
  const pending = el("div");
  const list = el("div");
  const inbox = el("div");
  const nights = el("div");
  const recheck = el("button", "plain recheck", "Re-check my stash");
  recheck.onclick = () => recheckNow(recheck);
  panel.append(head, sub, who, crew, tasteLine, drop, fileInput, examples, paste, notice, pending, recheck, inbox, nights, list);
  document.body.append(toggle, panel);

  // ----- cards -----
  function field(dl, label, value, missingText) {
    dl.append(el("dt", "", label));
    dl.append(value ? el("dd", "", value) : el("dd", "missing", missingText || "not stated"));
  }
  function when(event) {
    if (!event.start) return "";
    const date = new Date(event.start);
    const opts = { weekday: "short", month: "short", day: "numeric" };
    const midnight = date.getHours() === 0 && date.getMinutes() === 0;
    if (!midnight) Object.assign(opts, { hour: "numeric", minute: "2-digit" });
    return date.toLocaleString("en-US", opts);
  }
  function price(event) {
    if (event.price_min === null) return "";
    if (event.price_min === 0 && !event.price_max) return "Free";
    if (event.price_max && event.price_max !== event.price_min) {
      return `${event.price_min === 0 ? "Free" : "$" + event.price_min} to $${event.price_max}`;
    }
    return `$${event.price_min}`;
  }
  function isPast(event) {
    if (!event.start) return false;
    const today = new Date(); today.setHours(0, 0, 0, 0);
    return new Date(event.start) < today;
  }

  // Correct what the reader got wrong. Each changed field is recorded as an online eval.
  function fixForm(event) {
    const form = el("div", "fix");
    const input = (label, type, value) => {
      const box = el("label", "", label);
      const i = el("input");
      i.type = type; i.value = value ?? "";
      box.append(i); form.append(box);
      return i;
    };
    const title = input("Title", "text", event.title);
    const start = input("When", "datetime-local", event.start ? event.start.slice(0, 16) : "");
    const venue = input("Venue", "text", event.venue);
    const cost = input("Price in $ (blank if not stated)", "number", event.price_min);
    cost.min = "0"; cost.step = "1";
    const ageBox = el("label", "", "Age");
    const age = el("select");
    Object.entries({ ...AGE_LABEL, not_stated: "Not stated" }).forEach(([k, v]) => { const o = el("option", "", v); o.value = k; age.append(o); });
    age.value = event.age_rule;
    ageBox.append(age); form.append(ageBox);
    const row = el("div", "actions");
    const save = el("button", "primary", "Save fix"), cancel = el("button", "", "Cancel");
    cancel.onclick = () => form.remove();
    row.append(save, cancel); form.append(row);
    save.onclick = async () => {
      const price = cost.value === "" ? null : Number(cost.value);
      const body = { title: title.value.trim(), venue: venue.value.trim(), age_rule: age.value,
        start: start.value ? start.value + ":00" : null, price_min: price,
        price_max: price === null ? null : Math.max(price, event.price_max ?? price) };
      try {
        const r = await api(withAge(`/stash/${event.id}`), { method: "PATCH",
          headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
        say("", r.changed.length ? "Fixed. Thanks, that helps the reader get better." : "Nothing changed.");
      } catch (err) { say("error", err.message); }
      refresh();
    };
    return form;
  }

  function card(item, isPending) {
    const { event, verdict } = item;
    const node = el("div", "card" + (isPast(event) ? " past" : "") + (isPending ? " pending" : ""));
    const top = el("div", "top");
    top.append(el("h3", "", event.title));
    if (!isPending) {
      const remove = el("button", "plain", "Remove");
      remove.onclick = async () => { await api(`/stash/${event.id}`, { method: "DELETE" }); refresh(); };
      const fixIt = el("button", "plain", "Fix");
      fixIt.onclick = () => { if (!node.querySelector(".fix")) node.insertBefore(fixForm(event), node.children[2]); };
      const buttons = el("span");
      buttons.append(fixIt, remove);
      top.append(buttons);
    }
    node.append(top, el("div", "verdict " + verdict.status, verdict.line));

    const dl = el("dl");
    field(dl, "When", when(event) || event.date_text_raw, "date not readable");
    field(dl, "Where", [event.venue, event.neighborhood || event.address].filter(Boolean).join(", "));
    field(dl, "Price", price(event));
    field(dl, "Age", AGE_LABEL[event.age_rule]);
    node.append(dl);

    if (verdict.flags.length) {
      const flags = el("div", "flags");
      verdict.flags.forEach((f) => flags.append(el("span", "flag", f)));
      node.append(flags);
    }
    (event.intake_notes || []).forEach((n) => node.append(el("div", "note", n)));
    const quote = event.age_evidence_quote || event.evidence_quote;
    if (quote) {
      const from = event.source_name ? ` (${event.source_name})` : "";
      node.append(el("div", "quote", `Read from the ${event.source_type}${from}: "${quote}"`));
    }
    if (!isPending && event.verify_status !== "unverified") {
      const result = checks[event.id];
      const box = el("div", "check " + event.verify_status);
      box.append(el("strong", "", CHECK_LABEL[event.verify_status]));
      (result ? result.diffs : []).forEach((d) => box.append(el("div", "", d)));
      if (result && result.official_url) {
        const link = el("a", "", "Open the listing");
        link.href = result.official_url; link.target = "_blank"; link.rel = "noopener";
        box.append(link);
      }
      node.append(box);
    }
    if (!isPending && !isPast(event)) {
      const actions = el("div", "actions");
      const again = event.verify_status !== "unverified";
      const button = el("button", "", again ? "Check again" : "Check the listing");
      button.onclick = async () => {
        button.disabled = true; button.textContent = "Checking, about 15 seconds...";
        try {
          const done = await api(withAge(`/stash/${event.id}/check`), { method: "POST" });
          checks[event.id] = done.check;
        } catch (err) { say("error", err.message); }
        refresh();
      };
      const calendar = el("button", "", "Add to calendar");
      const text = el("button", "", "Text the group");
      calendar.onclick = () => propose("calendar", [event.id], node);
      text.onclick = () => propose("group_text", [event.id], node);
      actions.append(button, calendar, text);
      node.append(actions);
    }
    if (isPending) {
      const actions = el("div", "actions");
      const keep = el("button", "primary", "Save it"), drop = el("button", "", "Discard");
      keep.onclick = async () => {
        const r = await api(withAge("/stash/save"), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(event) });
        dropPending(node); refresh();
        if (r.merged) say("", r.merged); else lookUp(event);
      };
      drop.onclick = () => dropPending(node);
      actions.append(keep, drop);
      if (!item.several) node.append(el("div", "quote", "I'm not sure I read this right. Check it before saving."));
      node.append(actions);
    }
    return node;
  }

  // ----- approvals -----
  // The server prepares the action and waits. Nothing is produced until Approve.
  async function propose(kind, ids, node, stop = null) {
    node.querySelector(".approval")?.remove();
    const box = el("div", "approval");
    box.append(el("div", "", "Preparing..."));
    node.append(box);
    let action;
    try {
      const body = { kind, event_ids: ids, stop, youngest_age: youngestAge() ? Number(youngestAge()) : null };
      ({ action } = await api("/stash/actions", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }));
    } catch (err) { box.replaceChildren(el("div", "", err.message)); return; }

    const approve = el("button", "primary", "Approve"), cancel = el("button", "", "Cancel");
    const row = el("div", "actions");
    row.append(approve, cancel);
    box.replaceChildren(el("strong", "", "Waiting for your approval: " + action.summary), el("pre", "", action.payload));
    if (action.warning) box.append(el("div", "note", action.warning));
    box.append(row);

    cancel.onclick = async () => {
      await api(`/stash/actions/${action.id}/reject`, { method: "POST" });
      box.replaceChildren(el("div", "", "Cancelled. Nothing was created."));
    };
    approve.onclick = async () => {
      const done = (await api(`/stash/actions/${action.id}/approve`, { method: "POST" })).action;
      if (done.kind === "calendar") {
        const link = el("a");
        link.href = URL.createObjectURL(new Blob([done.payload], { type: "text/calendar" }));
        link.download = done.filename;
        link.click();
        box.replaceChildren(el("div", "", "Approved. The calendar file was downloaded."));
      } else {
        await navigator.clipboard.writeText(done.payload).catch(() => {});
        box.replaceChildren(el("div", "", "Approved. The message is copied, paste it in your chat."), el("pre", "", done.payload));
      }
    };
  }

  // ----- actions -----
  function say(kind, text) {
    notice.className = text ? "notice " + kind : "";
    notice.textContent = text || "";
  }

  // Notices left by the background re-checker when a listing changes.
  async function refreshInbox() {
    const notes = await api("/stash/inbox").catch(() => []);
    inbox.replaceChildren(...notes.map((n) => {
      const box = el("div", "check inbox " + (n.kind === "Coming up" ? "confirmed" : "conflict"));
      box.append(el("strong", "", `${n.kind || "Changed since you saved it"}: ${n.title}`));
      n.lines.forEach((line) => box.append(el("div", "", line)));
      if (n.url) {
        const link = el("a", "", "Open the listing");
        link.href = n.url; link.target = "_blank"; link.rel = "noopener";
        box.append(link);
      }
      const ok = el("button", "plain", "Got it");
      ok.onclick = async () => { await api(`/stash/inbox/${n.id}/read`, { method: "POST" }); box.remove(); };
      box.append(ok);
      return box;
    }));
  }

  async function recheckNow(button) {
    button.disabled = true; button.textContent = "Re-checking, up to a minute...";
    try {
      const r = await api("/stash/recheck/mine", { method: "POST" });
      say("", r.checked || r.notices
        ? `Re-checked ${r.checked} event${r.checked === 1 ? "" : "s"}, ${r.notices} new notice${r.notices === 1 ? "" : "s"}.`
        : "Nothing coming up needs a re-check.");
    } catch (err) { say("error", err.message); }
    button.disabled = false; button.textContent = "Re-check my stash";
    refresh();
  }

  async function refreshProfile() {
    try {
      const p = await api("/stash/profile");
      if (!youngestAge() && p.youngest_age) {
        localStorage.setItem("o2n_youngest", p.youngest_age);
        ageInput.value = p.youngest_age;
      }
      if (document.activeElement !== crewInput) {
        crewInput.value = (p.friends || []).map((f) => (f.name ? `${f.name}: ${f.start}` : f.start)).join("\n");
      }
      tasteLine.textContent = p.tastes.length ? `You tend to save: ${p.tastes.join(", ")}` : "";
    } catch (err) { tasteLine.textContent = ""; }
  }

  // A plan per upcoming saved event (or pair): dinner or drinks nearby, then the event.
  async function refreshNights() {
    let plans = [];
    try { plans = await api(withAge("/stash/nights")); } catch (err) { /* optional */ }
    if (!plans.length) return nights.replaceChildren();
    const head = el("h3", "nights-head", "Make a night of it");
    const nodes = plans.map((p) => {
      const node = el("div", "card pairing");
      node.append(el("div", "verdict can_go", p.night));
      const steps = el("ol", "steps");
      p.steps.forEach((s) => steps.append(el("li", "", s)));
      node.append(steps);
      let cost = "About $" + Math.round(p.cost_per_person) + " per person";
      if (!p.cost_complete) cost += ", plus tickets whose price isn't stated";
      node.append(el("div", "note", cost + (p.stop ? ". Food: " + p.stop.cost_note + "." : ".")));
      if (p.travel && p.travel.length) {
        const trips = el("ul", "trips");
        p.travel.forEach((t) => {
          const leg = (r) => (r ? `${r.minutes} min${r.lines.length ? " (" + r.lines.join(", ") + ")" : ""}` : "no route");
          const li = el("li", t.flags.length ? "far" : "",
            `${t.name}, from ${t.start}: ${leg(t.there)} there, ${leg(t.home)} home`);
          if (t.flags.length) li.append(el("span", "", ` · ${t.flags.join("; ")}`));
          trips.append(li);
        });
        node.append(trips);
      }
      if (p.stop && p.stop.maps_url) {
        const link = el("a", "", p.stop.name + " on Google Maps");
        link.href = p.stop.maps_url; link.target = "_blank"; link.rel = "noopener";
        node.append(link);
      }
      const row = el("div", "actions");
      const text = el("button", "", "Text the group the plan");
      const calendar = el("button", "", "Add the plan to calendar");
      text.onclick = () => propose("group_text", p.event_ids, node, p.stop);
      calendar.onclick = () => propose("calendar", p.event_ids, node, p.stop);
      row.append(text, calendar);
      node.append(row);
      return node;
    });
    nights.replaceChildren(head, ...nodes);
  }

  async function refresh() {
    refreshInbox();
    refreshProfile();
    refreshNights();
    try {
      const items = await api(withAge("/stash"));
      toggle.querySelector(".count").textContent = items.length;
      list.replaceChildren(...(items.length
        ? items.map((item) => card(item, false))
        : [el("div", "empty", "Nothing saved yet. Share your first flyer above.")]));
      document.dispatchEvent(new CustomEvent("stash:changed", { detail: { user: user(), count: items.length } }));
    } catch (err) { say("error", err.message); }
  }

  // The flyer left out the price or age rule: search for the official listing and fill it in.
  function missing(event) { return event.price_min == null || event.age_rule === "not_stated"; }
  async function lookUp(event) {
    if (!missing(event) || isPast(event)) return;
    say("busy", `Looking up the ${event.price_min == null ? "price" : "age rule"} for ${event.title} on the official listing...`);
    try {
      const done = await api(withAge(`/stash/${event.id}/check`), { method: "POST" });
      checks[event.id] = done.check;
      say("", "");
    } catch (err) { say("error", err.message); }
    refresh();
  }

  function dropPending(node) {
    node.remove();
    if (!pending.querySelector(".card")) pending.replaceChildren();
  }

  async function share(form) {
    if (youngestAge()) form.append("youngest_age", youngestAge());
    say("busy", "Reading it...");
    pending.replaceChildren();
    try {
      const item = await api("/stash", { method: "POST", body: form });
      say("", "");
      if (item.events) {
        const head = el("div", "quote", `This lists ${item.events.length} events. Save the ones you want.`);
        pending.replaceChildren(head, ...item.events.map((e) => card({ ...e, several: true }, true)));
      } else if (item.saved && item.merged) { say("", item.merged); refresh(); }
      else if (item.saved) { refresh(); lookUp(item.event); }
      else pending.replaceChildren(card(item, true));
    } catch (err) { say("error", err.message); }
  }
  function shareFile(file) {
    if (!file || !file.type.startsWith("image/")) return say("error", "That isn't an image. Try a screenshot.");
    const form = new FormData();
    form.append("file", file);
    share(form);
  }
  function shareText() {
    const value = textInput.value.trim();
    if (!value) return;
    const form = new FormData();
    form.append(/^https?:\/\/\S+$/i.test(value) ? "url" : "text", value);
    textInput.value = "";
    share(form);
  }

  // ----- wiring -----
  toggle.onclick = () => panel.classList.toggle("open");
  close.onclick = () => panel.classList.remove("open");
  drop.onclick = () => fileInput.click();
  fileInput.onchange = () => { shareFile(fileInput.files[0]); fileInput.value = ""; };
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); shareFile(e.dataTransfer.files[0]); };
  panel.addEventListener("paste", (e) => {
    const file = [...e.clipboardData.files].find((f) => f.type.startsWith("image/"));
    if (file) { e.preventDefault(); shareFile(file); }
  });
  addButton.onclick = shareText;
  nameInput.onchange = () => {
    const name = nameInput.value.trim().toLowerCase().replace(/[^a-z0-9_-]/g, "");
    if (name) localStorage.setItem("o2n_user", name);
    nameInput.value = user();
    refresh();
  };
  ageInput.onchange = async () => {
    localStorage.setItem("o2n_youngest", ageInput.value);
    const age = parseInt(ageInput.value, 10);
    try {
      await api("/stash/profile", { method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ youngest_age: Number.isNaN(age) ? null : age }) });
    } catch (err) { /* the local copy still works */ }
    refresh();
  };

  crewInput.onchange = async () => {
    try {
      await api("/stash/profile", { method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ friends: parseCrew() }) });
    } catch (err) { say("error", err.message); }
    refresh();
  };

  window.Stash = { user, youngestAge, refresh, open: () => panel.classList.add("open") };
  refresh();
})();
