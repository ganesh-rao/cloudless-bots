const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

class CloudlessMapPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._tool = "nogo";
    this._draft = [];
    this._image = null;
    this._busy = false;
    this._message = "";
    this._built = false;
    this._tab = "rooms";
    this._selectedRoom = null;
    this._roomsKey = "";
    this._zonesKey = "";
    this._schedulesKey = "";
    this._historyKey = "";
    this._statusKey = "";
    this._scheduleRooms = new Set();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._built) this._build();
    this._sync();
  }

  set panel(_panel) {}
  set narrow(narrow) {
    this._narrow = Boolean(narrow);
    if (this._built) this.classList.toggle("narrow", this._narrow);
  }

  _build() {
    this._built = true;
    this.shadowRoot.innerHTML = `
      <style>
        :host {
          display: block;
          height: 100%;
          color: var(--primary-text-color, #1c2430);
          background: var(--primary-background-color, #f4f6f8);
          font-family: var(--paper-font-body1_-_font-family, "Segoe UI", system-ui, sans-serif);
        }
        .app { display: grid; grid-template-rows: auto 1fr; height: 100%; }
        header {
          display: flex;
          justify-content: space-between;
          gap: 12px;
          align-items: center;
          padding: 16px 18px;
          border-bottom: 1px solid var(--divider-color, #d7dee6);
          background: var(--card-background-color, #fff);
        }
        h1, h2, h3 { margin: 0; }
        h1 { font-size: 1.25rem; }
        .status { color: var(--secondary-text-color, #5b6775); margin-top: 4px; }
        .wrap { display: grid; grid-template-columns: minmax(320px, 1fr) 380px; min-height: 0; }
        :host(.narrow) .wrap, .wrap.narrow { grid-template-columns: 1fr; }
        .map { padding: 16px; overflow: auto; }
        canvas {
          max-width: 100%;
          background: #10161d;
          cursor: crosshair;
          border-radius: 12px;
          box-shadow: 0 8px 24px rgba(16, 22, 29, 0.18);
        }
        .side {
          border-left: 1px solid var(--divider-color, #d7dee6);
          background: var(--card-background-color, #fff);
          padding: 16px;
          overflow: auto;
        }
        .tools, .row, .tabs, .chips { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
        .tools, .tabs { margin-bottom: 12px; }
        .row input, .merge-row select { flex: 1; min-width: 0; }
        .merge-row { display: flex; gap: 8px; margin-top: 8px; }
        .zone-row { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
        button, select, input {
          background: var(--card-background-color, #fff);
          color: var(--primary-text-color, #1c2430);
          border: 1px solid var(--divider-color, #d7dee6);
          border-radius: 8px;
          padding: 8px 10px;
          font: inherit;
        }
        button { cursor: pointer; }
        button.active, .tabs button.active, .chip.active {
          background: var(--primary-color, #0b6bcb);
          border-color: var(--primary-color, #0b6bcb);
          color: var(--text-primary-color, #fff);
        }
        .card {
          background: var(--secondary-background-color, #f4f6f8);
          border-radius: 12px;
          padding: 12px;
          margin-bottom: 10px;
        }
        .card.selected { outline: 2px solid var(--primary-color, #0b6bcb); }
        .muted { color: var(--secondary-text-color, #5b6775); font-size: 0.9rem; }
        .msg { min-height: 20px; color: var(--primary-color, #0b6bcb); margin-bottom: 8px; }
        .hint { margin: 0 0 12px; }
        .hidden { display: none; }
        label.day { display: inline-flex; align-items: center; gap: 4px; }
      </style>
      <div class="app">
        <header>
          <div>
            <h1>Cloudless Map</h1>
            <div class="status" id="status">Loading robot status…</div>
          </div>
          <button id="refresh">Refresh map</button>
        </header>
        <div class="wrap" id="wrap">
          <div class="map">
            <div class="tools">
              <button data-tool="nogo">Keep out</button>
              <button data-tool="nomop">Don't mop</button>
              <button data-tool="wall">Wall</button>
              <button data-tool="split">Split room</button>
              <button id="cancel-draw" type="button">Cancel</button>
            </div>
            <p class="muted hint" id="hint">Choose a tool, then tap the map.</p>
            <div class="msg" id="msg"></div>
            <canvas id="canvas"></canvas>
          </div>
          <div class="side">
            <div class="tabs">
              <button data-tab="rooms">Rooms</button>
              <button data-tab="zones">Keep-out</button>
              <button data-tab="schedules">Schedules</button>
              <button data-tab="history">History</button>
            </div>
            <div id="rooms"></div>
            <div id="zones" class="hidden"></div>
            <div id="schedule-pane" class="hidden">
              <div class="card">
                <div class="row">
                  <input id="sched-time" type="time" value="09:00" />
                  <label><input id="sched-enabled" type="checkbox" checked /> Enabled</label>
                </div>
                <div class="chips" id="sched-days"></div>
                <div class="muted" style="margin: 8px 0;">Rooms to clean. Leave all unselected for the whole home.</div>
                <div class="chips" id="sched-rooms"></div>
                <div class="row" style="margin-top: 10px;">
                  <button id="sched-save">Save schedule</button>
                </div>
              </div>
              <div id="schedules"></div>
            </div>
            <div id="history" class="hidden"></div>
          </div>
        </div>
      </div>
    `;
    const days = this.shadowRoot.getElementById("sched-days");
    DAYS.forEach((day, index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "chip active";
      button.dataset.day = String(index);
      button.textContent = day;
      button.addEventListener("click", () => button.classList.toggle("active"));
      days.appendChild(button);
    });
    this.shadowRoot.querySelectorAll("[data-tool]").forEach((button) => {
      button.addEventListener("click", () => {
        this._tool = button.dataset.tool;
        this._draft = [];
        this._syncTools();
        this._draw(this._camera());
      });
    });
    this.shadowRoot.querySelectorAll("[data-tab]").forEach((button) => {
      button.addEventListener("click", () => {
        this._tab = button.dataset.tab;
        this._syncTabs();
      });
    });
    this.shadowRoot.getElementById("refresh").addEventListener("click", () => {
      this._call("button.press", { entity_id: this._buttonId("Refresh Map") });
    });
    this.shadowRoot.getElementById("sched-save").addEventListener("click", () => this._saveSchedule());
    this.shadowRoot.getElementById("cancel-draw").addEventListener("click", () => this._cancelDraw());
    const canvas = this.shadowRoot.getElementById("canvas");
    canvas.addEventListener("click", (event) => this._onCanvas(event));
    window.addEventListener("keydown", (event) => {
      if (event.key === "Escape") this._cancelDraw();
    });
    this._syncTools();
    this._syncTabs();
  }

  _cancelDraw() {
    this._draft = [];
    this._message = "";
    this._draw(this._camera());
    this.shadowRoot.getElementById("msg").textContent = "";
  }

  _syncTools() {
    this.shadowRoot.querySelectorAll("[data-tool]").forEach((button) => {
      button.classList.toggle("active", button.dataset.tool === this._tool);
    });
    const hints = {
      nogo: "Tap two opposite corners of the area the robot should avoid.",
      nomop: "Tap two opposite corners of the area the robot should vacuum but not mop.",
      wall: "Tap two ends of a wall the robot should not cross.",
      split: this._selectedRoom
        ? `Draw a line across ${this._roomLabel(this._roomById(this._selectedRoom))} to split it.`
        : "Choose a room, then draw a line across it to split it.",
    };
    this.shadowRoot.getElementById("hint").textContent = hints[this._tool] || "";
  }

  _syncTabs() {
    this.shadowRoot.querySelectorAll("[data-tab]").forEach((button) => {
      button.classList.toggle("active", button.dataset.tab === this._tab);
    });
    this.shadowRoot.getElementById("rooms").classList.toggle("hidden", this._tab !== "rooms");
    this.shadowRoot.getElementById("zones").classList.toggle("hidden", this._tab !== "zones");
    this.shadowRoot.getElementById("schedule-pane").classList.toggle("hidden", this._tab !== "schedules");
    this.shadowRoot.getElementById("history").classList.toggle("hidden", this._tab !== "history");
  }

  _camera() {
    if (!this._hass) return null;
    return Object.values(this._hass.states).find((state) => state.entity_id.startsWith("camera.") && (state.attributes.rooms || state.attributes.friendly_name === "Map" || state.entity_id.includes("map")));
  }

  _vacuum() {
    if (!this._hass) return null;
    return Object.values(this._hass.states).find((state) => state.entity_id.startsWith("vacuum."));
  }

  _scheduleSensor() {
    return Object.values(this._hass.states).find((state) => state.entity_id.startsWith("sensor.") && state.attributes.schedules);
  }

  _historySensor() {
    return Object.values(this._hass.states).find((state) => state.entity_id.startsWith("sensor.") && state.attributes.sessions);
  }

  _buttonId(name) {
    const match = Object.values(this._hass.states).find((state) => state.entity_id.startsWith("button.") && state.attributes.friendly_name === name);
    return match ? match.entity_id : "button.refresh_map";
  }

  _rooms(camera) {
    return (camera && camera.attributes.rooms) || [];
  }

  _roomById(roomId) {
    return this._rooms(this._camera()).find((room) => Number(room.id) === Number(roomId));
  }

  _roomLabel(room) {
    if (!room) return "Room";
    const name = String(room.name || "").trim();
    if (!name || name === "Room" || name === "Custom") return `Room ${room.id}`;
    return name;
  }

  async _sync() {
    const camera = this._camera();
    this.shadowRoot.getElementById("msg").textContent = this._message;
    this._renderStatus();
    this._renderRooms(camera);
    this._renderZones(camera);
    this._renderScheduleRooms(camera);
    this._renderSchedules();
    this._renderHistory();
    this.shadowRoot.getElementById("wrap").classList.toggle("narrow", Boolean(this._narrow) || window.innerWidth < 900);
    if (camera) {
      await this._loadImage(camera.entity_id);
      this._draw(camera);
    }
  }

  _renderStatus() {
    const vacuum = this._vacuum();
    const battery = Object.values(this._hass.states).find((state) => state.entity_id.startsWith("sensor.") && state.attributes.device_class === "battery");
    const raw = vacuum ? vacuum.state : "unavailable";
    const activity = raw === "unavailable" || raw === "unknown" ? "Not connected" : raw.replaceAll("_", " ");
    const bits = [activity];
    if (battery && battery.state !== "unknown") bits.push(`${battery.state}% battery`);
    const text = bits.join(" · ");
    if (text === this._statusKey) return;
    this._statusKey = text;
    this.shadowRoot.getElementById("status").textContent = text;
  }

  async _loadImage(entityId) {
    try {
      const response = await this._hass.fetchWithAuth(`/api/camera_proxy/${entityId}?t=${Date.now()}`);
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const image = new Image();
      await new Promise((resolve, reject) => {
        image.onload = resolve;
        image.onerror = reject;
        image.src = url;
      });
      if (this._image && this._image.src) URL.revokeObjectURL(this._image.src);
      this._image = image;
    } catch (err) {
      this._message = "The map is not ready yet. It appears after the robot uploads one.";
    }
  }

  _px(camera, x, y) {
    const scale = camera.attributes.scale || 3;
    const grid = camera.attributes.grid_size || 50;
    const height = camera.attributes.height || 0;
    const px = ((x - (camera.attributes.left || 0)) / grid) * scale;
    const py = (height - 1 - ((y - (camera.attributes.top || 0)) / grid)) * scale;
    return { x: px, y: py };
  }

  _draw(camera) {
    const canvas = this.shadowRoot.getElementById("canvas");
    if (!this._image || !camera) return;
    canvas.width = this._image.width;
    canvas.height = this._image.height;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(this._image, 0, 0);
    this._drawZones(ctx, camera);
    if (this._draft.length) {
      ctx.strokeStyle = "#ffe08a";
      ctx.lineWidth = 2;
      ctx.beginPath();
      this._draft.forEach((point, index) => {
        if (index === 0) ctx.moveTo(point.x, point.y);
        else ctx.lineTo(point.x, point.y);
      });
      if (this._draft.length === 2 && (this._tool === "nogo" || this._tool === "nomop")) {
        const [a, b] = this._draft;
        ctx.strokeRect(Math.min(a.x, b.x), Math.min(a.y, b.y), Math.abs(a.x - b.x), Math.abs(a.y - b.y));
      } else {
        ctx.stroke();
      }
    }
  }

  _drawZones(ctx, camera) {
    const walls = camera.attributes.virtual_walls || [];
    const zones = camera.attributes.no_go_zones || [];
    const mops = camera.attributes.no_mop_zones || [];
    ctx.lineWidth = 2;
    ctx.strokeStyle = "#ff6b6b";
    walls.forEach((wall) => {
      const a = this._px(camera, wall[0], wall[1]);
      const b = this._px(camera, wall[2], wall[3]);
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.stroke();
    });
    const drawRect = (rect, color) => {
      const a = this._px(camera, rect[0], rect[1]);
      const b = this._px(camera, rect[2], rect[3]);
      ctx.strokeStyle = color;
      ctx.strokeRect(Math.min(a.x, b.x), Math.min(a.y, b.y), Math.abs(a.x - b.x), Math.abs(a.y - b.y));
    };
    zones.forEach((rect) => drawRect(rect, "#ffb020"));
    mops.forEach((rect) => drawRect(rect, "#4dabf7"));
  }

  _onCanvas(event) {
    const camera = this._camera();
    const canvas = this.shadowRoot.getElementById("canvas");
    if (!camera || !canvas.width) return;
    const rect = canvas.getBoundingClientRect();
    const point = {
      x: (event.clientX - rect.left) * (canvas.width / rect.width),
      y: (event.clientY - rect.top) * (canvas.height / rect.height),
    };
    this._draft.push(point);
    if (this._draft.length < 2) {
      this._draw(camera);
      return;
    }
    const start = this._mm(camera, this._draft[0]);
    const end = this._mm(camera, this._draft[1]);
    this._draft = [];
    if (this._tool === "wall") {
      const walls = [...(camera.attributes.virtual_walls || []), [start.x, start.y, end.x, end.y]];
      this._service("set_restricted_zones", { walls, zones: camera.attributes.no_go_zones || [], no_mops: camera.attributes.no_mop_zones || [] });
    } else if (this._tool === "nogo") {
      const zones = [...(camera.attributes.no_go_zones || []), [start.x, start.y, end.x, end.y]];
      this._service("set_restricted_zones", { walls: camera.attributes.virtual_walls || [], zones, no_mops: camera.attributes.no_mop_zones || [] });
    } else if (this._tool === "nomop") {
      const noMops = [...(camera.attributes.no_mop_zones || []), [start.x, start.y, end.x, end.y]];
      this._service("set_restricted_zones", { walls: camera.attributes.virtual_walls || [], zones: camera.attributes.no_go_zones || [], no_mops: noMops });
    } else if (this._tool === "split") {
      const roomId = this._selectedRoom;
      if (!roomId) {
        this._message = "Choose a room first, then draw a line across it.";
        this.shadowRoot.getElementById("msg").textContent = this._message;
        return;
      }
      this._service("split_room", { room: Number(roomId), line: [start.x, start.y, end.x, end.y] });
    }
  }

  _mm(camera, point) {
    const scale = camera.attributes.scale || 3;
    const grid = camera.attributes.grid_size || 50;
    const height = camera.attributes.height || 0;
    const px = Math.floor(point.x / scale);
    const py = height - 1 - Math.floor(point.y / scale);
    return {
      x: (camera.attributes.left || 0) + px * grid,
      y: (camera.attributes.top || 0) + py * grid,
    };
  }

  _renderRooms(camera) {
    const root = this.shadowRoot.getElementById("rooms");
    const rooms = this._rooms(camera);
    const key = JSON.stringify({ rooms, selected: this._selectedRoom });
    if (key === this._roomsKey && root.childElementCount) return;
    this._roomsKey = key;
    root.replaceChildren();
    if (!rooms.length) {
      const empty = document.createElement("div");
      empty.className = "muted";
      empty.textContent = "No rooms yet. The map appears after the robot uploads one.";
      root.appendChild(empty);
      return;
    }
    rooms.forEach((room) => {
      const card = document.createElement("div");
      card.className = "card" + (Number(this._selectedRoom) === Number(room.id) ? " selected" : "");
      const title = document.createElement("strong");
      title.textContent = this._roomLabel(room);
      const renameRow = document.createElement("div");
      renameRow.className = "row";
      renameRow.style.marginTop = "8px";
      const input = document.createElement("input");
      input.value = this._roomLabel(room);
      input.setAttribute("aria-label", `Rename ${this._roomLabel(room)}`);
      const rename = document.createElement("button");
      rename.textContent = "Rename";
      rename.addEventListener("click", () => this._service("rename_room", { room: Number(room.id), name: input.value }));
      renameRow.append(input, rename);
      const actions = document.createElement("div");
      actions.className = "row";
      actions.style.marginTop = "8px";
      const clean = document.createElement("button");
      clean.textContent = "Clean";
      clean.addEventListener("click", () => this._cleanRoom(room.id));
      const split = document.createElement("button");
      split.textContent = "Split";
      split.addEventListener("click", () => {
        this._selectedRoom = Number(room.id);
        this._tool = "split";
        this._message = `Draw a line across ${this._roomLabel(room)} to split it.`;
        this._syncTools();
        this._renderRooms(camera);
      });
      actions.append(clean, split);
      const mergeRow = document.createElement("div");
      mergeRow.className = "merge-row";
      const merge = document.createElement("select");
      merge.setAttribute("aria-label", `Merge ${this._roomLabel(room)} with`);
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = "Merge with…";
      merge.appendChild(placeholder);
      rooms.filter((other) => other.id !== room.id).forEach((other) => {
        const option = document.createElement("option");
        option.value = String(other.id);
        option.textContent = this._roomLabel(other);
        merge.appendChild(option);
      });
      const mergeBtn = document.createElement("button");
      mergeBtn.textContent = "Merge";
      mergeBtn.addEventListener("click", () => {
        if (!merge.value) {
          this._message = "Choose the other room to merge with.";
          this.shadowRoot.getElementById("msg").textContent = this._message;
          return;
        }
        const other = this._roomById(merge.value);
        if (!window.confirm(`Merge ${this._roomLabel(room)} with ${this._roomLabel(other)}?`)) return;
        this._service("merge_rooms", { rooms: [Number(room.id), Number(merge.value)] });
      });
      mergeRow.append(merge, mergeBtn);
      card.append(title, renameRow, actions, mergeRow);
      card.addEventListener("click", (event) => {
        if (event.target.closest("button, input, select")) return;
        this._selectedRoom = Number(room.id);
        this._renderRooms(camera);
        this._syncTools();
      });
      root.appendChild(card);
    });
  }

  _renderZones(camera) {
    const root = this.shadowRoot.getElementById("zones");
    if (!camera) {
      root.innerHTML = `<div class="muted">The map is not ready yet.</div>`;
      return;
    }
    const walls = camera.attributes.virtual_walls || [];
    const zones = camera.attributes.no_go_zones || [];
    const mops = camera.attributes.no_mop_zones || [];
    const key = JSON.stringify({ walls, zones, mops });
    if (key === this._zonesKey && root.childElementCount) return;
    this._zonesKey = key;
    const items = [
      ...walls.map((item, index) => ({ kind: "walls", index, label: `Wall ${index + 1}` })),
      ...zones.map((item, index) => ({ kind: "zones", index, label: `Keep-out area ${index + 1}` })),
      ...mops.map((item, index) => ({ kind: "no_mops", index, label: `Don't mop area ${index + 1}` })),
    ];
    root.replaceChildren();
    if (!items.length) {
      const empty = document.createElement("div");
      empty.className = "muted";
      empty.textContent = "No keep-out areas yet. Choose a tool, then tap the map.";
      root.appendChild(empty);
      return;
    }
    items.forEach((item) => {
      const card = document.createElement("div");
      card.className = "card";
      const row = document.createElement("div");
      row.className = "zone-row";
      const label = document.createElement("span");
      label.textContent = item.label;
      const remove = document.createElement("button");
      remove.textContent = "Remove";
      remove.addEventListener("click", () => {
        const next = { walls: [...walls], zones: [...zones], no_mops: [...mops] };
        next[item.kind].splice(item.index, 1);
        this._service("set_restricted_zones", next);
      });
      row.append(label, remove);
      card.appendChild(row);
      root.appendChild(card);
    });
  }

  _renderScheduleRooms(camera) {
    const root = this.shadowRoot.getElementById("sched-rooms");
    const rooms = this._rooms(camera);
    const key = JSON.stringify(rooms.map((room) => [room.id, room.name]));
    if (root.dataset.key === key) return;
    root.dataset.key = key;
    root.replaceChildren();
    rooms.forEach((room) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "chip" + (this._scheduleRooms.has(Number(room.id)) ? " active" : "");
      button.textContent = this._roomLabel(room);
      button.addEventListener("click", () => {
        const id = Number(room.id);
        if (this._scheduleRooms.has(id)) this._scheduleRooms.delete(id);
        else this._scheduleRooms.add(id);
        button.classList.toggle("active");
      });
      root.appendChild(button);
    });
  }

  _renderSchedules() {
    const sensor = this._scheduleSensor();
    const root = this.shadowRoot.getElementById("schedules");
    const schedules = (sensor && sensor.attributes.schedules) || [];
    const rooms = this._rooms(this._camera());
    const key = JSON.stringify({ schedules, rooms });
    if (key === this._schedulesKey && root.childElementCount) return;
    this._schedulesKey = key;
    root.replaceChildren();
    if (!schedules.length) {
      const empty = document.createElement("div");
      empty.className = "muted";
      empty.textContent = "No schedules yet. Add one above.";
      root.appendChild(empty);
      return;
    }
    schedules.forEach((task) => {
      const card = document.createElement("div");
      card.className = "card";
      const title = document.createElement("div");
      title.innerHTML = `<strong></strong> <span class="muted"></span>`;
      title.querySelector("strong").textContent = task.time;
      title.querySelector(".muted").textContent = task.enabled ? "Enabled" : "Disabled";
      const detail = document.createElement("div");
      detail.className = "muted";
      const roomNames = (task.rooms || []).map((id) => this._roomLabel(rooms.find((room) => Number(room.id) === Number(id)) || { id, name: "Room" }));
      detail.textContent = `${task.once ? "Once" : (task.days || []).join(", ")} · ${roomNames.length ? roomNames.join(", ") : "Whole home"}`;
      const row = document.createElement("div");
      row.className = "row";
      const toggle = document.createElement("button");
      toggle.textContent = task.enabled ? "Disable" : "Enable";
      toggle.addEventListener("click", () => {
        this._service("save_schedule", {
          id: task.id,
          enabled: !task.enabled,
          time: task.time,
          repeats: task.repeats,
          once: task.once,
          rooms: task.rooms || [],
          suction_level: task.suction_level,
          water_volume: task.water_volume,
        });
      });
      const remove = document.createElement("button");
      remove.textContent = "Delete";
      remove.addEventListener("click", () => {
        if (!window.confirm(`Delete the ${task.time} schedule?`)) return;
        this._service("delete_schedule", { id: Number(task.id) });
      });
      row.append(toggle, remove);
      card.append(title, detail, row);
      root.appendChild(card);
    });
  }

  _renderHistory() {
    const sensor = this._historySensor();
    const root = this.shadowRoot.getElementById("history");
    const attrs = (sensor && sensor.attributes) || {};
    const sessions = attrs.sessions || [];
    const key = JSON.stringify({ state: sensor && sensor.state, sessions, totals: attrs.total_cleaning_time });
    if (key === this._historyKey && root.childElementCount) return;
    this._historyKey = key;
    root.replaceChildren();
    const totals = document.createElement("div");
    totals.className = "card muted";
    if (!sensor) {
      totals.textContent = "Cleaning totals appear after the robot connects.";
    } else {
      totals.textContent = `${sensor.state} cleans · ${this._formatMinutes(attrs.total_cleaning_time)} · ${this._formatArea(attrs.total_cleaned_area)}`;
    }
    root.appendChild(totals);
    if (!sessions.length) {
      const empty = document.createElement("div");
      empty.className = "muted";
      empty.textContent = "No cleans recorded here yet.";
      root.appendChild(empty);
      return;
    }
    sessions.forEach((session) => {
      const card = document.createElement("div");
      card.className = "card";
      const when = session.ended || session.started;
      const date = document.createElement("div");
      date.textContent = when ? new Date(when * 1000).toLocaleString() : "Unknown time";
      const detail = document.createElement("div");
      detail.className = "muted";
      detail.textContent = this._sessionDetail(session);
      card.append(date, detail);
      root.appendChild(card);
    });
  }

  _formatMinutes(value) {
    const minutes = Number(value);
    if (!Number.isFinite(minutes)) return "0 min";
    if (minutes < 120) return `${minutes} min`;
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    return rest ? `${hours.toLocaleString()} h ${rest} min` : `${hours.toLocaleString()} h`;
  }

  _formatArea(value) {
    const area = Number(value);
    if (!Number.isFinite(area)) return "0 m²";
    return `${area.toLocaleString()} m²`;
  }

  _sessionDetail(session) {
    const bits = [];
    if (session.cleaning_time != null && session.cleaning_time !== "") {
      bits.push(this._formatMinutes(session.cleaning_time));
    }
    if (session.cleaned_area != null && session.cleaned_area !== "") {
      bits.push(this._formatArea(session.cleaned_area));
    }
    if (!bits.length) {
      bits.push(session.completed ? "Completed clean" : "Clean ended");
    } else {
      bits.push(session.completed ? "completed" : "ended");
    }
    return bits.join(" · ");
  }

  async _saveSchedule() {
    const repeats = DAYS.map((_, index) => this.shadowRoot.querySelector(`[data-day="${index}"]`).classList.contains("active") ? "1" : "0").join("");
    await this._service("save_schedule", {
      enabled: this.shadowRoot.getElementById("sched-enabled").checked,
      time: this.shadowRoot.getElementById("sched-time").value,
      repeats,
      once: repeats === "0000000",
      rooms: [...this._scheduleRooms],
    });
  }

  async _cleanRoom(roomId) {
    const vacuum = this._vacuum();
    if (!vacuum) {
      this._message = "The robot is not connected yet.";
      this.shadowRoot.getElementById("msg").textContent = this._message;
      return;
    }
    if (this._busy) return;
    this._busy = true;
      this._message = "Starting a room clean…";
    this.shadowRoot.getElementById("msg").textContent = this._message;
    try {
      await this._hass.callService("vacuum", "clean_area", {
        entity_id: vacuum.entity_id,
        cleaning_area_id: [String(roomId)],
      });
      this._message = "Room clean started.";
    } catch (err) {
      this._message = err.message || "The robot could not start that clean.";
    } finally {
      this._busy = false;
      this.shadowRoot.getElementById("msg").textContent = this._message;
    }
  }

  async _service(name, data) {
    if (this._busy) return;
    this._busy = true;
      this._message = "Sending the change to the robot…";
    this.shadowRoot.getElementById("msg").textContent = this._message;
    try {
      await this._hass.callService("cloudless_bots", name, data);
      this._message = "The robot accepted the change. The map will refresh in a moment.";
      setTimeout(() => this._sync(), 2500);
    } catch (err) {
      this._message = err.message || "The robot could not save that change.";
    } finally {
      this._busy = false;
      this.shadowRoot.getElementById("msg").textContent = this._message;
    }
  }

  async _call(service, data) {
    const [domain, name] = service.split(".");
    await this._hass.callService(domain, name, data);
  }
}

if (!customElements.get("cloudless-map-panel")) {
  customElements.define("cloudless-map-panel", CloudlessMapPanel);
}
