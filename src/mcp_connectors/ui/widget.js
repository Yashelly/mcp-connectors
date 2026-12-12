"use strict";
(() => {
    const host = window.openai;
    const root = document.querySelector("main");
    const app = root.dataset.app;
    const status = (message) => {
        const node = document.createElement("p");
        node.setAttribute("role", "status");
        node.textContent = message;
        return node;
    };
    const make = (tag, label = "") => {
        const node = document.createElement(tag);
        node.textContent = label;
        return node;
    };
    const button = (label, action) => {
        const node = make("button", label);
        node.type = "button";
        node.addEventListener("click", action);
        return node;
    };
    let serial = 0;
    const pending = new Map();
    const send = (payload) => window.parent.postMessage({ jsonrpc: "2.0", ...payload }, "*");
    function request(method, params) {
        const id = ++serial;
        return new Promise((resolve, reject) => {
            const timer = setTimeout(() => {
                pending.delete(id);
                reject(new Error("Host request timed out."));
            }, 20000);
            pending.set(id, {
                resolve: value => { clearTimeout(timer); resolve(value); },
                reject: () => { clearTimeout(timer); reject(new Error("Host rejected the request.")); },
            });
            send({ id, method, params });
        });
    }
    async function tool(name, args) {
        const response = await request("tools/call", { name, arguments: args });
        if (response.isError)
            throw new Error("Tool call failed.");
        return response;
    }
    const rows = (value) => Array.isArray(value) ? value.filter(v => v && typeof v === "object") : [];
    function imageBlock(list) {
        return list?.find(image => image.type === "image" && typeof image.data === "string" &&
            image.data.length <= 14_000_000 && /^[A-Za-z0-9+/]+={0,2}$/.test(image.data) &&
            /^(image\/png|image\/jpeg|image\/webp)$/.test(image.mimeType || ""));
    }
    const imageURL = (block) => `data:${block.mimeType};base64,${block.data}`;
    function applyTheme(theme) {
        if (theme === "light" || theme === "dark")
            document.documentElement.style.colorScheme = theme;
    }
    const text = (value) => typeof value === "number" || typeof value === "string" ? String(value) : "Unknown";
    function link(parent, value, label) {
        if (typeof value !== "string")
            return;
        try {
            const url = new URL(value);
            if (url.protocol !== "https:" || url.username || url.password)
                return;
            const anchor = make("a", label);
            anchor.href = url.href;
            anchor.target = "_blank";
            anchor.rel = "noopener noreferrer";
            parent.append(anchor);
        }
        catch { /* Missing or malformed source link. */ }
    }
    function gallery(result, data) {
        const images = rows(data.images);
        if (!images.length) {
            root.append(status("No photographs available."));
            return;
        }
        let active = Math.max(0, Math.min(images.length - 1, host?.widgetState?.privateContent?.activeImageIndex || 0));
        const selected = new Set();
        const loaded = new Map();
        const demo = imageBlock(result._meta?.images || result.content);
        if (demo)
            loaded.set(0, demo);
        const message = status("");
        const preview = make("img");
        const counter = make("p");
        const thumbs = make("nav");
        thumbs.setAttribute("aria-label", "Photographs");
        const actions = make("div");
        actions.className = "actions";
        const check = make("input");
        check.type = "checkbox";
        const label = make("label", "Select for analysis ");
        label.append(check);
        check.addEventListener("change", () => {
            if (check.checked && selected.size === 3) {
                check.checked = false;
                message.textContent = "Select up to three photographs.";
            }
            else if (check.checked)
                selected.add(active);
            else
                selected.delete(active);
        });
        async function load(index) {
            let block = loaded.get(index);
            if (!block) {
                const reply = await tool("get_image", { image_id: images[index].image_id, thumbnail: false });
                block = imageBlock(reply.content);
            }
            if (!block)
                throw new Error("Original photograph unavailable.");
            return block;
        }
        async function show(index) {
            active = (index + images.length) % images.length;
            const current = active;
            check.checked = selected.has(active);
            counter.textContent = `${active + 1} / ${images.length}`;
            preview.alt = `Photograph ${active + 1}`;
            preview.hidden = true;
            message.textContent = "Loading photograph…";
            for (let n = 0; n < thumbs.children.length; n++)
                thumbs.children[n].setAttribute("aria-pressed", String(n === active));
            try {
                const block = await load(current);
                if (active !== current)
                    return;
                if (!demo) {
                    loaded.clear();
                    loaded.set(current, block);
                }
                preview.src = imageURL(block);
                preview.hidden = false;
                message.textContent = "";
            }
            catch {
                if (active === current)
                    message.textContent = "Photograph unavailable.";
            }
        }
        function download(block, index) {
            const anchor = make("a");
            anchor.download = `photograph-${index + 1}.${block.mimeType.split("/")[1]}`;
            anchor.href = imageURL(block);
            anchor.click();
        }
        actions.append(button("Previous", () => void show(active - 1)), button("Next", () => void show(active + 1)), button("Fullscreen", () => void request("ui/request-display-mode", { mode: "fullscreen" })
            .catch(() => { message.textContent = "Fullscreen is unavailable."; })), label, button("Download original", () => {
            const index = active;
            void load(index).then(block => download(block, index))
                .catch(() => { message.textContent = "Download unavailable."; });
        }));
        const picker = make("input");
        picker.type = "file";
        picker.multiple = true;
        picker.accept = "image/png,image/jpeg,image/webp";
        picker.hidden = true;
        const analyze = button("Analyze selected images", () => {
            if (!selected.size) {
                message.textContent = "Select at least one photograph.";
                return;
            }
            message.textContent = "Download the selected photographs, then attach them in chat.";
            if (host?.uploadFile && host.setWidgetState) {
                message.textContent = "Choose the downloaded photographs to attach to this app.";
                picker.click();
            }
        });
        picker.addEventListener("change", async () => {
            const chosen = Array.from(picker.files || []);
            const selectedIndices = [...selected];
            const selectedImages = selectedIndices.map(index => images[index].image_id);
            if (!chosen.length || chosen.length !== selectedImages.length || chosen.length > 3 ||
                chosen.some(file => !picker.accept.split(",").includes(file.type) || file.size > 10 * 1024 * 1024)) {
                message.textContent = "Choose one supported file per selected photograph.";
                return;
            }
            analyze.disabled = true;
            try {
                const authorized = [];
                const digestKey = (digest) => new Uint8Array(digest).join(",");
                const available = await Promise.all(selectedIndices.map(async (index) => {
                    const block = await load(index);
                    const raw = Uint8Array.from(atob(block.data), c => c.charCodeAt(0));
                    return digestKey(await crypto.subtle.digest("SHA-256", raw));
                }));
                for (const file of chosen) {
                    const digest = digestKey(await crypto.subtle.digest("SHA-256", await file.arrayBuffer()));
                    const index = available.indexOf(digest);
                    if (index < 0)
                        throw new Error("File does not match the selected photograph.");
                    available.splice(index, 1);
                }
                for (const file of chosen) {
                    const value = await host.uploadFile(file);
                    if (!value.fileId)
                        throw new Error("Missing file ID.");
                    authorized.push(value.fileId);
                }
                await host.setWidgetState({
                    modelContent: { listingId: data.listing_id, selectedImages, purpose: "Analyze the user-selected photographs" },
                    privateContent: { activeImageIndex: active },
                    imageIds: authorized,
                });
                message.textContent = "Files attached to the widget. Ask about the photographs in chat.";
                await request("ui/message", { role: "user", content: [{
                            type: "text", text: "Describe the visible details in these selected photographs. State which observations require independent verification."
                        }] }).catch(() => undefined);
            }
            catch {
                message.textContent = "Widget file transfer failed. Attach the downloaded photographs in chat.";
            }
            finally {
                picker.value = "";
                analyze.disabled = false;
            }
        });
        actions.append(analyze, picker);
        images.forEach((image, index) => {
            const thumb = button(String(index + 1), () => void show(index));
            thumb.setAttribute("aria-label", `Photograph ${index + 1}`);
            thumbs.append(thumb);
            if (!demo && index < 6) {
                const observer = new IntersectionObserver(entries => {
                    if (!entries.some(entry => entry.isIntersecting))
                        return;
                    observer.disconnect();
                    void tool("get_image", { image_id: image.image_id, thumbnail: true }).then(result => {
                        const block = imageBlock(result.content);
                        if (!block || !thumb.isConnected)
                            return;
                        const photo = make("img");
                        photo.alt = "";
                        photo.src = imageURL(block);
                        thumb.className = "thumbnail";
                        thumb.replaceChildren(photo);
                    }).catch(() => undefined);
                });
                observer.observe(thumb);
            }
        });
        root.onkeydown = event => {
            if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
                event.preventDefault();
                void show(active + (event.key === "ArrowLeft" ? -1 : 1));
            }
        };
        preview.addEventListener("error", () => { message.textContent = "Image could not be decoded."; });
        root.append(preview, counter, thumbs, actions, message);
        link(root, data.canonical_url, "Open original listing");
        void show(active);
    }
    function render(result) {
        root.replaceChildren();
        root.setAttribute("aria-busy", "false");
        const data = result.structuredContent || {};
        if (app === "media-demo" || app === "car-gallery") {
            gallery(result, data);
            return;
        }
        const cards = make("div");
        cards.className = "cards";
        if (app === "market-comparison") {
            root.append(make("h2", "Comparable asking prices"), make("p", `Target ${text(data.target_price)} ${text(data.comparison_currency)} · Median ${text(data.median_price)}`), make("p", `Difference ${text(data.difference_from_median)} (${text(data.difference_from_median_percent)}%) · ${text(data.sample_size)} listings`), make("p", text(data.assessment).replaceAll("_", " ")));
            const distribution = make("ul");
            for (const [label, field] of [["Minimum", "minimum_price"], ["25th percentile", "percentile_25"],
                ["Median", "median_price"], ["75th percentile", "percentile_75"], ["Maximum", "maximum_price"]]) {
                if (typeof data[field] === "number")
                    distribution.append(make("li", `${label}: ${text(data[field])}`));
            }
            if (distribution.children.length)
                root.append(distribution);
            const criteria = make("details");
            criteria.append(make("summary", "Criteria and source coverage"), make("pre", JSON.stringify({ filters: data.comparison_filters, sources: data.source_coverage, countries: data.countries }, null, 2)));
            root.append(criteria);
            for (const limitation of Array.isArray(data.limitations) ? data.limitations : [])
                root.append(make("p", text(limitation)));
        }
        for (const row of rows(data.items || data.comparable_listings)) {
            const card = make("article");
            card.append(make("h2", text(row.title)));
            if (app === "car-explorer" && typeof row.listing_id === "string") {
                if (typeof row.cover_image_id === "string") {
                    const cover = make("img");
                    cover.alt = "Listing photograph";
                    cover.hidden = true;
                    card.append(cover);
                    const showCover = button("Load cover photograph", () => {
                        showCover.disabled = true;
                        void tool("get_image", { image_id: row.cover_image_id, thumbnail: true }).then(result => {
                            const block = imageBlock(result.content);
                            if (!block)
                                throw new Error("Image unavailable.");
                            cover.src = imageURL(block);
                            cover.hidden = false;
                            showCover.hidden = true;
                        }).catch(() => { showCover.textContent = "Photograph unavailable. Retry"; showCover.disabled = false; });
                    });
                    card.append(showCover);
                }
                card.append(button("View photographs", () => {
                    void tool("get_listing_images", { listing_id: row.listing_id }).then(result => {
                        root.replaceChildren(button("Back to results", () => render({ structuredContent: data })));
                        gallery(result, result.structuredContent || {});
                    }).catch(() => card.append(status("Gallery unavailable.")));
                }), button("View price history", () => {
                    void tool("get_car_price_history", { listing_id: row.listing_id }).then(result => {
                        const body = make("div");
                        for (const entry of rows(result.structuredContent?.observations)) {
                            body.append(make("p", `${text(entry.observed_at)} · ${text(entry.price_original)} ${text(entry.currency_original)}`));
                        }
                        if (!body.children.length)
                            body.append(status("No observed prices."));
                        root.replaceChildren(button("Back to results", () => render({ structuredContent: data })), body);
                    }).catch(() => card.append(status("Price history unavailable.")));
                }), button("Compare with market", () => {
                    void tool("compare_car_market", { listing_id: row.listing_id, comparison: {} }).then(result => {
                        const summary = result.structuredContent || {};
                        root.replaceChildren(button("Back to results", () => render({ structuredContent: data })), make("h2", "Market comparison"), make("p", `${text(summary.sample_size)} comparable listings · Median ${text(summary.median_price)} ${text(summary.comparison_currency)}`), make("p", text(summary.assessment).replaceAll("_", " ")));
                        for (const vehicle of rows(summary.comparable_listings))
                            link(root, vehicle.canonical_url, text(vehicle.title));
                    }).catch(() => card.append(status("Comparison unavailable.")));
                }));
            }
            if (app === "career-explorer") {
                const salary = row.salary_raw || (row.salary_min != null ? `${text(row.salary_min)}–${text(row.salary_max)} ${text(row.salary_currency)} / ${text(row.salary_period)}` : null);
                if (salary)
                    card.append(make("p", text(salary)));
                const detail = make("details");
                detail.append(make("summary", "Vacancy details"), make("p", `Remote eligibility: ${text(row.eligibility_evidence || row.remote_eligibility)}`), make("p", text(row.description)));
                card.append(detail);
            }
            for (const key of ["company_name", "location", "work_type", "price_raw", "year", "mileage_km", "engine",
                "fuel", "transmission", "drivetrain", "color", "first_seen_at", "fetched_at", "source"]) {
                if (row[key] != null)
                    card.append(make("p", `${key.replaceAll("_", " ")}: ${text(row[key])}`));
            }
            link(card, row.canonical_url || row.url, "Open listing");
            link(card, row.apply_url, "Open application page");
            cards.append(card);
        }
        root.append(cards.children.length ? cards : status(text(data.status || "No results.")));
    }
    window.addEventListener("message", event => {
        if (event.source !== window.parent || event.source === window || event.data?.jsonrpc !== "2.0")
            return;
        const { id, result, error, method, params } = event.data;
        if (typeof id === "number" && pending.has(id)) {
            const entry = pending.get(id);
            pending.delete(id);
            if (error)
                entry.reject();
            else
                entry.resolve(result);
        }
        else if (method === "ui/notifications/tool-result")
            render(params);
        else if (method === "ui/notifications/host-context-changed")
            applyTheme(params?.theme);
        else if (method === "ui/resource-teardown")
            send({ id, result: {} });
    });
    void request("ui/initialize", {
        appInfo: { name: "MCP Connectors", version: "1.0.0" },
        appCapabilities: {},
        protocolVersion: "2026-01-26",
    }).then(result => {
        applyTheme(result?.hostContext?.theme);
        send({ method: "ui/notifications/initialized" });
    })
        .catch(() => { root.replaceChildren(status("The host did not start the MCP Apps bridge.")); });
})();
