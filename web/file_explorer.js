import { app } from "../../scripts/app.js";

// Load the companion stylesheet from the same extension directory.
const cssLink = document.createElement("link");
cssLink.rel = "stylesheet";
cssLink.href = new URL("./file_explorer.css", import.meta.url).href;
if (!document.querySelector(`link[href="${cssLink.href}"]`)) {
    document.head.appendChild(cssLink);
}

const EXT = "Comfy.FileExplorer";

function safeJSON(value, fallback = {}) {
    try { return JSON.parse(value || "{}"); } catch { return fallback; }
}

app.registerExtension({
    name: EXT,
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== "FileExplorer") return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const result = onNodeCreated?.apply(this, arguments);

            const node = this;
            const widgets = node.widgets || [];
            const getWidget = (name) => widgets.find(w => w.name === name);
            const stateWidget = getWidget("explorer_state");
            if (stateWidget) {
                stateWidget.hidden = true;
                stateWidget.computeSize = () => [0, -4];
            }
            const dirWidget = getWidget("current_directory");
            const filterWidget = getWidget("file_type");
            const sortWidget = getWidget("sort_by");
            const sizeWidget = getWidget("thumbnail_size");

            let state = safeJSON(stateWidget?.value, {
                selected_paths: [], last_path: "", tree_width: 180
            });
            let files = [];
            let expanded = new Set();
            let anchorIndex = null;
            let lastClickedIndex = null;

            const root = document.createElement("div");
            root.className = "comfy-file-explorer";
            root.innerHTML = `
              <div class="fe-toolbar">
                <button class="fe-up" title="Parent directory">↑</button>
                <button class="fe-refresh" title="Refresh">↻</button>
                <span class="fe-current"></span>
              </div>
              <div class="fe-main">
                <div class="fe-tree"><div class="fe-tree-content"></div></div>
                <div class="fe-splitter" title="Drag to resize"></div>
                <div class="fe-files"><div class="fe-grid"></div></div>
              </div>
              <div class="fe-status"></div>`;
            const tree = root.querySelector(".fe-tree");
            const treeContent = root.querySelector(".fe-tree-content");
            const grid = root.querySelector(".fe-grid");
            const currentLabel = root.querySelector(".fe-current");
            const status = root.querySelector(".fe-status");

            function persist() {
                if (stateWidget) stateWidget.value = JSON.stringify(state);
                if (dirWidget) dirWidget.value = state.current_directory || dirWidget.value;
                node.setDirtyCanvas(true, true);
            }
            function currentDir() {
                return state.current_directory || dirWidget?.value || "";
            }
            function setDir(path) {
                state.current_directory = path;
                if (dirWidget) dirWidget.value = path;
                state.selected_paths = [];
                anchorIndex = lastClickedIndex = null;
                persist();
                refresh();
                renderTree(path);
            }
            async function getJSON(url) {
                const r = await fetch(url);
                const data = await r.json();
                if (!r.ok) throw new Error(data.error || r.statusText);
                return data;
            }
            async function refresh() {
                const path = currentDir();
                currentLabel.textContent = path || "Choose a directory";
                if (!path) {
                    grid.innerHTML = `<div class="fe-empty">Enter a directory path above to begin.</div>`;
                    return;
                }
                grid.innerHTML = `<div class="fe-empty">Loading…</div>`;
                try {
                    const q = new URLSearchParams({
                        path,
                        file_type: filterWidget?.value || "All files",
                        sort_by: sortWidget?.value || "Filename (ascending)"
                    });
                    const data = await getJSON(`/file_explorer/list?${q}`);
                    files = data.items || [];
                    renderFiles();
                    updateOutputs();
                } catch (e) {
                    grid.innerHTML = `<div class="fe-empty fe-error">${escapeHTML(e.message)}</div>`;
                }
            }
            function escapeHTML(s) {
                return String(s).replace(/[&<>"']/g, c => ({
                    "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"
                }[c]));
            }
            async function renderTree(path = "") {
                treeContent.innerHTML = "";
                try {
                    const q = new URLSearchParams({path});
                    const data = await getJSON(`/file_explorer/tree?${q}`);
                    const dirs = data.directories || [];
                    for (const dir of dirs) {
                        const row = document.createElement("div");
                        row.className = "fe-folder";
                        row.textContent = "📁 " + dir.name;
                        row.title = dir.path;
                        row.addEventListener("click", () => setDir(dir.path));
                        treeContent.appendChild(row);
                    }
                } catch (e) {
                    treeContent.textContent = e.message;
                }
            }
            function renderFiles() {
                grid.innerHTML = "";
                const selected = state.selected_paths || [];
                files.forEach((file, index) => {
                    const card = document.createElement("div");
                    card.className = "fe-file";
                    const selectionIndex = selected.indexOf(file.path);
                    if (selectionIndex >= 0) card.classList.add("selected");
                    const categoryIndex = selected.filter(p => {
                        const found = files.find(f => f.path === p);
                        return found && found.category === file.category;
                    }).indexOf(file.path);
                    const thumb = document.createElement("img");
                    thumb.src = `/file_explorer/thumbnail?path=${encodeURIComponent(file.path)}`;
                    thumb.loading = "lazy";
                    const thumbSize = Math.max(48, Math.min(512, Number(sizeWidget?.value || 128)));
                    thumb.style.width = thumb.style.height = `${thumbSize}px`;
                    card.style.width = `${thumbSize + 12}px`;
                    root.style.setProperty("--fe-thumb-size", `${thumbSize}px`);
                    const name = document.createElement("div");
                    name.className = "fe-name";
                    name.textContent = file.name;
                    card.append(thumb, name);
                    if (selectionIndex >= 0) {
                        const overall = document.createElement("span");
                        overall.className = "fe-number fe-overall";
                        overall.textContent = String(selectionIndex + 1);
                        card.appendChild(overall);
                        if (["image", "video", "audio", "txt"].includes(file.category)) {
                            const byType = selected.filter(p => {
                                const f = files.find(x => x.path === p);
                                return f && f.category === file.category;
                            });
                            const typeIndex = byType.indexOf(file.path);
                            const typeNumber = document.createElement("span");
                            typeNumber.className = "fe-number fe-type";
                            typeNumber.textContent = String(typeIndex + 1);
                            card.appendChild(typeNumber);
                        }
                    }
                    card.addEventListener("click", (ev) => selectFile(index, ev));
                    grid.appendChild(card);
                });
                status.textContent = `${selected.length} selected · ${files.length} files`;
            }
            function selectFile(index, ev) {
                const path = files[index].path;
                const selected = [...(state.selected_paths || [])];
                if (ev.shiftKey) {
                    const anchor = anchorIndex ?? lastClickedIndex ?? index;
                    const lo = Math.min(anchor, index), hi = Math.max(anchor, index);
                    const range = files.slice(lo, hi + 1).map(f => f.path);
                    state.selected_paths = ev.ctrlKey
                        ? [...new Set([...selected, ...range])]
                        : range;
                } else if (ev.ctrlKey) {
                    const at = selected.indexOf(path);
                    if (at >= 0) selected.splice(at, 1);
                    else selected.push(path);
                    state.selected_paths = selected;
                    anchorIndex = index;
                } else {
                    state.selected_paths = [path];
                    anchorIndex = index;
                }
                lastClickedIndex = index;
                state.last_path = path;
                persist();
                renderFiles();
                updateOutputs();
            }
            function updateOutputs() {
                const selected = state.selected_paths || [];
                const typeNames = { image: "IMAGE", video: "VIDEO", audio: "AUDIO", txt: "STRING", other: "STRING" };
                const categoryCounts = {};
                if (node.outputs) {
                    if (node.outputs[0]) node.outputs[0].name = "selected_paths_list";
                    if (node.outputs[1]) node.outputs[1].name = "selected_paths";
                    if (node.outputs[2]) node.outputs[2].name = "images (IMAGE_LIST)";
                    for (let i = 0; i < 9; i++) {
                        const output = node.outputs[i + 3];
                        if (!output) continue;
                        const path = selected[i];
                        const file = files.find(f => f.path === path);
                        if (!file) {
                            output.name = `slot_${i + 1}`;
                            output.type = "*";
                            continue;
                        }
                        const kind = file.category;
                        categoryCounts[kind] = (categoryCounts[kind] || 0) + 1;
                        const label = kind === "txt" ? "text" : kind;
                        output.name = `${label}${categoryCounts[kind]}`;
                        output.type = typeNames[kind] || "STRING";
                    }
                }
                status.textContent = `${selected.length} selected · ${files.length} files`;
                node.setDirtyCanvas(true, true);
            }

            root.querySelector(".fe-refresh").addEventListener("click", () => {
                state.selected_paths = [];
                anchorIndex = lastClickedIndex = null;
                persist(); refresh(); renderTree(currentDir()); updateOutputs();
            });
            root.querySelector(".fe-files").addEventListener("click", (ev) => {
                if (ev.target.closest(".fe-file")) return;
                state.selected_paths = [];
                anchorIndex = lastClickedIndex = null;
                persist(); renderFiles(); updateOutputs();
            });
            root.querySelector(".fe-up").addEventListener("click", () => {
                const p = currentDir();
                if (p) setDir(p.replace(/[\\/]+$/, "").replace(/[\\/][^\\/]*$/, "") || (p.startsWith("/") ? "/" : ""));
            });
            const splitter = root.querySelector(".fe-splitter");
            let dragging = false;
            splitter.addEventListener("pointerdown", e => {
                dragging = true; splitter.setPointerCapture(e.pointerId);
            });
            splitter.addEventListener("pointermove", e => {
                if (!dragging) return;
                const rect = root.querySelector(".fe-main").getBoundingClientRect();
                const width = Math.max(100, Math.min(rect.width * 0.55, e.clientX - rect.left));
                tree.style.width = `${width}px`;
                state.tree_width = width;
                persist();
            });
            splitter.addEventListener("pointerup", () => dragging = false);

            const domWidget = node.addDOMWidget("file_explorer_ui", "CUSTOM", root, {
                serialize: false,
                getValue: () => state,
                setValue: v => { state = typeof v === "string" ? safeJSON(v) : (v || {}); },
                getMinHeight: () => 280,
                getHeight: () => Math.max(300, (node.size?.[1] || 560) - 190),
                onResize: () => { root.style.height = `${Math.max(300, (node.size?.[1] || 560) - 190)}px`; },
            });
            tree.style.width = `${state.tree_width || 180}px`;

            for (const w of [dirWidget, filterWidget, sortWidget, sizeWidget]) {
                if (w) {
                    const old = w.callback;
                    w.callback = function(v) {
                        old?.call(this, v);
                        if (w === dirWidget) {
							state.current_directory = v;
							renderTree(v);
							refresh();
						} 
                        refresh();
                    };
                }
            }
            state.current_directory ||= dirWidget?.value || "";
            renderTree("");
            refresh();
            updateOutputs();

            node.onConfigure = function(info) {
                state = safeJSON(stateWidget?.value, state);
                state.current_directory ||= dirWidget?.value || "";
                refresh();
            };
            return result;
        };
    }
});
