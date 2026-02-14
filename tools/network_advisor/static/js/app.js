/**
 * Network Advisor AlpineJS component (multi-floor + recommendations)
 */
function advisor() {
    return {
        // Profile form
        profile: {
            square_feet: null,
            floors: 1,
            construction_type: 'wood',
            num_users: null,
            num_devices: null,
            has_iot: false,
            primary_usage: 'general',
        },
        profileOpen: true,
        saving: false,
        saveMsg: '',

        // Analysis
        analyzing: false,
        analysisError: '',
        result: null,  // AnalysisResponse

        // Multi-floor state
        floors: [],               // List[FloorplanResponse]
        activeFloor: 1,           // Currently viewed floor_number
        placements: {},           // {floor_number: [{ap_mac, x_percent, y_percent}]}
        recommendations: {},      // {floor_number: [{id, x_percent, y_percent, reason}]}
        placementsDirty: {},      // {floor_number: bool}

        // Upload state for new floor
        showUploadForm: false,
        uploadFloorNumber: 1,
        uploadFloorLabel: '',
        uploadSquareFeet: null,

        // UI state
        selectedAp: null,
        selectedGhost: null,      // id of clicked ghost recommendation
        uploadingFloorplan: false,
        savingPlacements: false,
        savePlacementsMsg: '',
        floorplanOpen: true,
        _dragMac: null,
        _dragIsPlaced: false,

        // Recommendation state
        recommending: false,
        explaining: false,
        explanation: '',

        // Diagnostics state
        diagOpen: false,
        diagSelectedMac: '',
        diagHours: 24,
        diagClients: [],
        diagResult: null,      // DiagnosticsResponse
        diagLoading: false,
        diagTimeline: [],
        diagTimelineTotal: 0,
        diagTimelineHasMore: false,
        diagTimelineOffset: 0,
        diagTimelineLoading: false,
        syslogStatus: { running: false, enabled: true, port: 5514, received: 0, parsed: 0, errors: 0 },

        async init() {
            await this.loadProfile();
            await this.loadFloors();
            await this.loadSyslogStatus();
            await this.loadDiagClients();
        },

        // --- Computed helpers ---

        get currentFloorplan() {
            return this.floors.find(f => f.floor_number === this.activeFloor) || null;
        },

        get currentPlacements() {
            return this.placements[this.activeFloor] || [];
        },

        get currentRecommendations() {
            return this.recommendations[this.activeFloor] || [];
        },

        get currentDirty() {
            return this.placementsDirty[this.activeFloor] || false;
        },

        get hasAnyFloor() {
            return this.floors.length > 0;
        },

        get nextFloorNumber() {
            if (this.floors.length === 0) return 1;
            return Math.max(...this.floors.map(f => f.floor_number)) + 1;
        },

        // --- Profile ---

        async loadProfile() {
            try {
                const resp = await fetch('/advisor/api/advisor/profile');
                if (resp.ok) {
                    const data = await resp.json();
                    if (data) {
                        this.profile.square_feet = data.square_feet;
                        this.profile.floors = data.floors ?? 1;
                        this.profile.construction_type = data.construction_type ?? 'wood';
                        this.profile.num_users = data.num_users;
                        this.profile.num_devices = data.num_devices;
                        this.profile.has_iot = data.has_iot ?? false;
                        this.profile.primary_usage = data.primary_usage ?? 'general';
                    }
                }
            } catch (e) {
                console.error('Failed to load profile:', e);
            }
        },

        async saveProfile() {
            this.saving = true;
            this.saveMsg = '';
            try {
                const resp = await fetch('/advisor/api/advisor/profile', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                    body: JSON.stringify(this.profile),
                });
                if (resp.ok) {
                    this.saveMsg = 'Saved';
                    setTimeout(() => { this.saveMsg = ''; }, 3000);
                } else {
                    this.saveMsg = 'Save failed';
                }
            } catch (e) {
                this.saveMsg = 'Save failed';
            } finally {
                this.saving = false;
            }
        },

        // --- Analysis ---

        async runAnalysis() {
            this.analyzing = true;
            this.analysisError = '';
            this.result = null;
            try {
                const resp = await fetch('/advisor/api/advisor/analyze', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                });
                if (!resp.ok) {
                    const err = await resp.json().catch(() => ({}));
                    throw new Error(err.detail || `HTTP ${resp.status}`);
                }
                this.result = await resp.json();
                this.profileOpen = false;
            } catch (e) {
                this.analysisError = e.message || 'Analysis failed';
            } finally {
                this.analyzing = false;
            }
        },

        // --- Multi-floor ---

        async loadFloors() {
            try {
                const resp = await fetch('/advisor/api/advisor/floorplan/');
                if (resp.ok) {
                    const data = await resp.json();
                    this.floors = data || [];
                    if (this.floors.length > 0) {
                        this.activeFloor = this.floors[0].floor_number;
                        // Load placements and recommendations for all floors
                        for (const f of this.floors) {
                            await this.loadPlacementsForFloor(f.floor_number);
                            await this.loadRecommendationsForFloor(f.floor_number);
                        }
                    }
                }
            } catch (e) {
                console.error('Failed to load floors:', e);
            }
        },

        async loadPlacementsForFloor(floorNum) {
            try {
                const resp = await fetch(`/advisor/api/advisor/floorplan/placements?floor=${floorNum}`);
                if (resp.ok) {
                    const data = await resp.json();
                    this.placements[floorNum] = data.map(p => ({
                        ap_mac: p.ap_mac,
                        x_percent: p.x_percent,
                        y_percent: p.y_percent,
                    }));
                }
            } catch (e) {
                console.error(`Failed to load placements for floor ${floorNum}:`, e);
            }
        },

        async loadRecommendationsForFloor(floorNum) {
            try {
                const resp = await fetch(`/advisor/api/advisor/floorplan/recommendations?floor=${floorNum}`);
                if (resp.ok) {
                    const data = await resp.json();
                    this.recommendations[floorNum] = data;
                }
            } catch (e) {
                console.error(`Failed to load recommendations for floor ${floorNum}:`, e);
            }
        },

        switchFloor(floorNum) {
            this.activeFloor = floorNum;
            this.selectedAp = null;
            this.selectedGhost = null;
            this.explanation = '';
        },

        openAddFloor() {
            this.showUploadForm = true;
            this.uploadFloorNumber = this.nextFloorNumber;
            this.uploadFloorLabel = '';
            this.uploadSquareFeet = null;
        },

        cancelAddFloor() {
            this.showUploadForm = false;
        },

        triggerUpload() {
            this.$refs.floorplanFileInput.click();
        },

        async handleFloorplanUpload(event) {
            const file = event.target.files[0];
            if (!file) return;

            this.uploadingFloorplan = true;
            try {
                const formData = new FormData();
                formData.append('file', file);
                formData.append('floor_number', this.uploadFloorNumber);
                if (this.uploadFloorLabel) {
                    formData.append('floor_label', this.uploadFloorLabel);
                }
                if (this.uploadSquareFeet) {
                    formData.append('square_feet', this.uploadSquareFeet);
                }

                const resp = await fetch('/advisor/api/advisor/floorplan/upload', {
                    method: 'POST',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                    body: formData,
                });
                if (!resp.ok) {
                    const err = await resp.json().catch(() => ({}));
                    throw new Error(err.detail || `Upload failed: HTTP ${resp.status}`);
                }
                const newFloor = await resp.json();

                // Update floors list
                const idx = this.floors.findIndex(f => f.floor_number === newFloor.floor_number);
                if (idx >= 0) {
                    this.floors[idx] = newFloor;
                } else {
                    this.floors.push(newFloor);
                    this.floors.sort((a, b) => a.floor_number - b.floor_number);
                }

                this.placements[newFloor.floor_number] = [];
                this.recommendations[newFloor.floor_number] = [];
                this.placementsDirty[newFloor.floor_number] = false;
                this.activeFloor = newFloor.floor_number;
                this.showUploadForm = false;
            } catch (e) {
                alert(e.message || 'Upload failed');
            } finally {
                this.uploadingFloorplan = false;
                event.target.value = '';
            }
        },

        async deleteFloorplan() {
            const label = this.currentFloorplan?.floor_label || `Floor ${this.activeFloor}`;
            if (!confirm(`Delete ${label} and all its AP placements?`)) return;
            try {
                const resp = await fetch(`/advisor/api/advisor/floorplan/?floor=${this.activeFloor}`, {
                    method: 'DELETE',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                if (resp.ok) {
                    const num = this.activeFloor;
                    this.floors = this.floors.filter(f => f.floor_number !== num);
                    delete this.placements[num];
                    delete this.recommendations[num];
                    delete this.placementsDirty[num];
                    this.selectedAp = null;
                    this.selectedGhost = null;
                    this.explanation = '';

                    if (this.floors.length > 0) {
                        this.activeFloor = this.floors[0].floor_number;
                    } else {
                        this.activeFloor = 1;
                    }
                }
            } catch (e) {
                alert('Failed to delete floorplan');
            }
        },

        async savePlacements() {
            this.savingPlacements = true;
            this.savePlacementsMsg = '';
            try {
                const resp = await fetch('/advisor/api/advisor/floorplan/placements', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                    body: JSON.stringify({
                        floor_number: this.activeFloor,
                        placements: this.currentPlacements,
                    }),
                });
                if (resp.ok) {
                    this.placementsDirty[this.activeFloor] = false;
                    this.savePlacementsMsg = 'Saved';
                    setTimeout(() => { this.savePlacementsMsg = ''; }, 3000);
                } else {
                    this.savePlacementsMsg = 'Save failed';
                }
            } catch (e) {
                this.savePlacementsMsg = 'Save failed';
            } finally {
                this.savingPlacements = false;
            }
        },

        // --- Recommendations ---

        get canRecommend() {
            return this.currentFloorplan && this.currentFloorplan.square_feet;
        },

        async runRecommend() {
            if (!this.canRecommend) return;
            this.recommending = true;
            this.explanation = '';
            try {
                const resp = await fetch('/advisor/api/advisor/floorplan/recommend', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                    body: JSON.stringify({ floor_number: this.activeFloor }),
                });
                if (!resp.ok) {
                    const err = await resp.json().catch(() => ({}));
                    throw new Error(err.detail || `Recommend failed: HTTP ${resp.status}`);
                }
                const data = await resp.json();
                this.recommendations[this.activeFloor] = data;
            } catch (e) {
                alert(e.message || 'Recommendation failed');
            } finally {
                this.recommending = false;
            }
        },

        async runExplain() {
            this.explaining = true;
            this.explanation = '';
            try {
                const resp = await fetch('/advisor/api/advisor/floorplan/recommend/explain', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                    body: JSON.stringify({ floor_number: this.activeFloor }),
                });
                if (!resp.ok) {
                    const err = await resp.json().catch(() => ({}));
                    throw new Error(err.detail || `Explain failed: HTTP ${resp.status}`);
                }
                const data = await resp.json();
                this.explanation = data.explanation || 'No explanation available.';
            } catch (e) {
                this.explanation = 'Failed to get AI explanation. Is Ollama running?';
            } finally {
                this.explaining = false;
            }
        },

        toggleGhostPopover(recId) {
            this.selectedGhost = this.selectedGhost === recId ? null : recId;
            this.selectedAp = null;
        },

        acceptGhost(recId) {
            // Just remove the ghost — user drags a real AP chip to that area
            const recs = this.recommendations[this.activeFloor] || [];
            this.recommendations[this.activeFloor] = recs.filter(r => r.id !== recId);
            this.selectedGhost = null;
        },

        async dismissGhost(recId) {
            // Remove from local state
            const recs = this.recommendations[this.activeFloor] || [];
            this.recommendations[this.activeFloor] = recs.filter(r => r.id !== recId);
            this.selectedGhost = null;

            // Remove from DB
            try {
                await fetch(`/advisor/api/advisor/floorplan/recommendations?floor=${this.activeFloor}`, {
                    method: 'DELETE',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                // Reload to sync (may have removed all)
                await this.loadRecommendationsForFloor(this.activeFloor);
            } catch (e) {
                console.error('Failed to dismiss ghost:', e);
            }
        },

        getGhostPopoverStyle(rec) {
            let left = rec.x_percent;
            let top = rec.y_percent;
            if (left > 70) {
                return `right: ${100 - left + 3}%; top: ${top}%; transform: translateY(-50%);`;
            }
            return `left: ${left + 3}%; top: ${top}%; transform: translateY(-50%);`;
        },

        // --- AP Data Helpers ---

        get apList() {
            if (!this.result || !this.result.snapshot) return [];
            return this.result.snapshot.ap_details || [];
        },

        getApInfo(mac) {
            return this.apList.find(ap => ap.mac === mac) || null;
        },

        getApLabel(mac) {
            const ap = this.getApInfo(mac);
            if (ap && ap.name) return ap.name;
            return mac ? mac.slice(-5).replace(':', '') : '?';
        },

        isApOnline(mac) {
            const ap = this.getApInfo(mac);
            return ap ? ap.state === 1 : false;
        },

        getApClients(mac) {
            const ap = this.getApInfo(mac);
            return ap ? (ap.num_sta || 0) : 0;
        },

        getApModel(mac) {
            const ap = this.getApInfo(mac);
            return ap ? (ap.model || 'Unknown') : 'Unknown';
        },

        get placedMacs() {
            // Macs placed across ALL floors
            const macs = new Set();
            for (const floorNum of Object.keys(this.placements)) {
                for (const p of this.placements[floorNum]) {
                    macs.add(p.ap_mac);
                }
            }
            return macs;
        },

        get unplacedAps() {
            const placed = this.placedMacs;
            return this.apList.filter(ap => !placed.has(ap.mac));
        },

        // --- Drag & Drop ---

        onChipDragStart(event, mac) {
            this._dragMac = mac;
            this._dragIsPlaced = false;
            event.dataTransfer.effectAllowed = 'move';
            event.dataTransfer.setData('text/plain', mac);
        },

        onIconDragStart(event, mac) {
            this._dragMac = mac;
            this._dragIsPlaced = true;
            event.dataTransfer.effectAllowed = 'move';
            event.dataTransfer.setData('text/plain', mac);
            this.selectedAp = null;
        },

        onFloorplanDragOver(event) {
            event.preventDefault();
            event.dataTransfer.dropEffect = 'move';
        },

        onFloorplanDrop(event) {
            event.preventDefault();
            const mac = this._dragMac || event.dataTransfer.getData('text/plain');
            if (!mac) return;

            const container = this.$refs.floorplanContainer;
            if (!container) return;

            const rect = container.getBoundingClientRect();
            const x = ((event.clientX - rect.left) / rect.width) * 100;
            const y = ((event.clientY - rect.top) / rect.height) * 100;

            const xClamped = Math.max(0, Math.min(100, x));
            const yClamped = Math.max(0, Math.min(100, y));

            // Ensure array exists for this floor
            if (!this.placements[this.activeFloor]) {
                this.placements[this.activeFloor] = [];
            }

            if (this._dragIsPlaced) {
                const existing = this.placements[this.activeFloor].find(p => p.ap_mac === mac);
                if (existing) {
                    existing.x_percent = xClamped;
                    existing.y_percent = yClamped;
                }
            } else {
                // Remove from any floor first
                for (const floorNum of Object.keys(this.placements)) {
                    this.placements[floorNum] = this.placements[floorNum].filter(p => p.ap_mac !== mac);
                }
                if (!this.placements[this.activeFloor]) {
                    this.placements[this.activeFloor] = [];
                }
                this.placements[this.activeFloor].push({
                    ap_mac: mac,
                    x_percent: xClamped,
                    y_percent: yClamped,
                });
            }

            this.placementsDirty[this.activeFloor] = true;
            this._dragMac = null;
            this._dragIsPlaced = false;
        },

        // --- Popover ---

        togglePopover(mac) {
            this.selectedAp = this.selectedAp === mac ? null : mac;
            this.selectedGhost = null;
        },

        closePopover() {
            this.selectedAp = null;
            this.selectedGhost = null;
        },

        getPopoverStyle(placement) {
            let left = placement.x_percent;
            let top = placement.y_percent;
            if (left > 70) {
                return `right: ${100 - left + 3}%; top: ${top}%; transform: translateY(-50%);`;
            }
            return `left: ${left + 3}%; top: ${top}%; transform: translateY(-50%);`;
        },

        reassignAp(oldMac, newMac) {
            if (oldMac === newMac) return;
            const floorPlacements = this.placements[this.activeFloor] || [];
            const p = floorPlacements.find(pl => pl.ap_mac === oldMac);
            if (!p) return;
            // Remove any existing placement for newMac across all floors
            for (const floorNum of Object.keys(this.placements)) {
                this.placements[floorNum] = this.placements[floorNum].filter(pl => pl.ap_mac !== newMac);
            }
            p.ap_mac = newMac;
            this.placementsDirty[this.activeFloor] = true;
            this.selectedAp = newMac;
        },

        removePlacement(mac) {
            if (!this.placements[this.activeFloor]) return;
            this.placements[this.activeFloor] = this.placements[this.activeFloor].filter(p => p.ap_mac !== mac);
            this.placementsDirty[this.activeFloor] = true;
            this.selectedAp = null;
        },

        // --- Helpers ---

        get scoreColor() {
            if (!this.result) return 'var(--text-muted)';
            const s = this.result.score;
            if (s >= 80) return 'var(--success)';
            if (s >= 50) return 'var(--warning)';
            return 'var(--error)';
        },

        get scoreDash() {
            const circ = 2 * Math.PI * 50;
            if (!this.result) return circ;
            return circ - (this.result.score / 100) * circ;
        },

        get circumference() {
            return 2 * Math.PI * 50;
        },

        groupedRecs() {
            if (!this.result) return {};
            const groups = {};
            for (const rec of this.result.recommendations) {
                if (!groups[rec.category]) groups[rec.category] = [];
                groups[rec.category].push(rec);
            }
            return groups;
        },

        floorTabLabel(floor) {
            return floor.floor_label || `Floor ${floor.floor_number}`;
        },

        // --- Diagnostics ---

        async loadSyslogStatus() {
            try {
                const resp = await fetch('/advisor/api/advisor/diagnostics/status');
                if (resp.ok) {
                    this.syslogStatus = await resp.json();
                }
            } catch (e) {
                console.error('Failed to load syslog status:', e);
            }
        },

        async loadDiagClients() {
            try {
                const resp = await fetch(`/advisor/api/advisor/diagnostics/clients?hours=${this.diagHours}`);
                if (resp.ok) {
                    this.diagClients = await resp.json();
                }
            } catch (e) {
                console.error('Failed to load diag clients:', e);
            }
            await this.loadSyslogStatus();
        },

        async runDiagnose() {
            if (!this.diagSelectedMac) return;
            this.diagLoading = true;
            this.diagResult = null;
            this.diagTimeline = [];
            this.diagTimelineOffset = 0;
            try {
                const resp = await fetch(
                    `/advisor/api/advisor/diagnostics/diagnose?client_mac=${encodeURIComponent(this.diagSelectedMac)}&hours=${this.diagHours}`
                );
                if (resp.ok) {
                    this.diagResult = await resp.json();
                }
            } catch (e) {
                console.error('Diagnose failed:', e);
            } finally {
                this.diagLoading = false;
            }
            await this.loadTimeline();
        },

        async loadTimeline() {
            if (!this.diagSelectedMac) return;
            this.diagTimelineLoading = true;
            try {
                const resp = await fetch(
                    `/advisor/api/advisor/diagnostics/events?client_mac=${encodeURIComponent(this.diagSelectedMac)}&hours=${this.diagHours}&limit=50&offset=${this.diagTimelineOffset}`
                );
                if (resp.ok) {
                    const data = await resp.json();
                    if (this.diagTimelineOffset === 0) {
                        this.diagTimeline = data.events;
                    } else {
                        this.diagTimeline = this.diagTimeline.concat(data.events);
                    }
                    this.diagTimelineTotal = data.total;
                    this.diagTimelineHasMore = data.has_more;
                }
            } catch (e) {
                console.error('Failed to load timeline:', e);
            } finally {
                this.diagTimelineLoading = false;
            }
        },

        async loadMoreTimeline() {
            this.diagTimelineOffset += 50;
            await this.loadTimeline();
        },

        formatTime(isoStr) {
            if (!isoStr) return '';
            try {
                const d = new Date(isoStr);
                return d.toLocaleString(undefined, {
                    month: 'short', day: 'numeric',
                    hour: '2-digit', minute: '2-digit', second: '2-digit',
                });
            } catch (e) {
                return isoStr;
            }
        },
    };
}
