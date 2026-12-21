/* ==========================================================================
   Piano/Band Playlist — Client Interactivity (Vanilla JS)
   ========================================================================== */

(function () {
    'use strict';

    /* ----------------------------------------------------------------------
       CSRF & Toast Helpers
       ---------------------------------------------------------------------- */
    function getCookie(name) {
        const value = `; ${document.cookie}`;
        const parts = value.split(`; ${name}=`);
        if (parts.length === 2) return parts.pop().split(';').shift();
        return '';
    }

    function getCsrfToken() {
        const meta = document.querySelector('meta[name="csrf-token"]');
        return (meta && meta.content) || getCookie('csrftoken');
    }

    function showToast(message, variant = 'success') {
        let container = document.getElementById('toast-container');
        if (!container) {
            container = document.createElement('div');
            container.id = 'toast-container';
            container.className = 'toast-container';
            document.body.appendChild(container);
        }
        const toast = document.createElement('div');
        toast.className = `toast toast-${variant}`;
        toast.textContent = message;
        container.appendChild(toast);
        setTimeout(() => {
            toast.style.opacity = '0';
            toast.style.transform = 'translateY(8px)';
            toast.style.transition = 'all 0.2s ease';
            setTimeout(() => toast.remove(), 220);
        }, 2600);
    }

    /* ----------------------------------------------------------------------
       1. AJAX Setlist Star Toggle (Main list & Detail page)
       ---------------------------------------------------------------------- */
    document.addEventListener('click', async (event) => {
        const btn = event.target.closest('[data-toggle-setlist]');
        if (!btn) return;
        event.preventDefault();
        event.stopPropagation();

        const url = btn.dataset.toggleSetlist;
        btn.disabled = true;

        try {
            const resp = await fetch(url, {
                method: 'POST',
                headers: {
                    'X-CSRFToken': getCsrfToken(),
                    'X-Requested-With': 'XMLHttpRequest',
                },
            });
            const data = await resp.json();
            if (!resp.ok || !data.ok) {
                throw new Error(data.error || '셋리스트 변경에 실패했습니다.');
            }

            const isSetlist = Boolean(data.is_setlist);
            btn.classList.toggle('active', isSetlist);
            btn.classList.remove('pop');
            void btn.offsetWidth;
            btn.classList.add('pop');
            btn.setAttribute('aria-pressed', String(isSetlist));
            btn.title = isSetlist ? '셋리스트에서 제거' : '셋리스트에 추가';

            const labelEl = btn.querySelector('[data-setlist-label]');
            if (labelEl) {
                labelEl.textContent = isSetlist ? '셋리스트 선정됨' : '셋리스트 추가';
            }

            const songRow = btn.closest('.song-item');
            if (songRow) {
                songRow.dataset.setlist = isSetlist ? '1' : '0';
            }

            const statSetlist = document.getElementById('stat-setlist-count');
            if (statSetlist && typeof data.setlist_count === 'number') {
                statSetlist.textContent = data.setlist_count;
            }

            if (typeof window.__applyPlaylistFilters === 'function') {
                window.__applyPlaylistFilters();
            }

            showToast(
                isSetlist ? '★ 셋리스트에 추가되었습니다.' : '셋리스트에서 제외되었습니다.',
                isSetlist ? 'amber' : 'success'
            );
        } catch (err) {
            showToast(err.message || '요청 처리 중 오류가 발생했습니다.', 'error');
        } finally {
            btn.disabled = false;
        }
    });

    /* ----------------------------------------------------------------------
       2. AJAX Quick Status Selector (Detail page)
       ---------------------------------------------------------------------- */
    const quickStatusSelect = document.querySelector('[data-quick-status-url]');
    if (quickStatusSelect) {
        quickStatusSelect.addEventListener('change', async () => {
            const url = quickStatusSelect.dataset.quickStatusUrl;
            const status = quickStatusSelect.value;
            try {
                const resp = await fetch(url, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': getCsrfToken(),
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                    body: JSON.stringify({ status }),
                });
                const data = await resp.json();
                if (!resp.ok || !data.ok) {
                    throw new Error(data.error || '상태 변경에 실패했습니다.');
                }
                const statusBadge = document.getElementById('detail-status-badge');
                if (statusBadge) {
                    statusBadge.className = `badge badge-status-${data.status}`;
                    statusBadge.textContent = data.status_display;
                }
                showToast(`연습 상태가 "${data.status_display}"(으)로 변경되었습니다.`);
            } catch (err) {
                showToast(err.message || '상태 변경 실패', 'error');
            }
        });
    }

    /* ----------------------------------------------------------------------
       3. Playlist Main Page: Real-time Search, Filters, Sorting, View Toggle
       ---------------------------------------------------------------------- */
    const songsContainer = document.getElementById('songs-container');
    if (songsContainer) {
        const searchInput = document.getElementById('playlist-search');
        const searchClear = document.getElementById('search-clear-btn');
        const sortSelect = document.getElementById('playlist-sort');
        const visibleCountEl = document.getElementById('visible-count');
        const emptyState = document.getElementById('playlist-empty');
        const resetFiltersBtn = document.getElementById('reset-filters-btn');
        const viewButtons = document.querySelectorAll('[data-view-mode]');

        const validParts = ['PIANO', 'BAND', 'VOCAL'];
        const rawInitCat = (songsContainer.dataset.initCategory || 'ALL').toUpperCase();
        const initCategories =
            rawInitCat && rawInitCat !== 'ALL'
                ? rawInitCat
                      .split(',')
                      .map((c) => c.trim())
                      .filter((c) => validParts.includes(c))
                : [];

        const state = {
            q: (songsContainer.dataset.initQ || '').trim(),
            categories: initCategories,
            status: songsContainer.dataset.initStatus || 'ALL',
            hasSheets: songsContainer.dataset.initHasSheets === '1',
            setlistOnly: songsContainer.dataset.initSetlist === '1',
            sort: songsContainer.dataset.initSort || 'number',
        };

        // Restore view mode
        const savedView = localStorage.getItem('pb_playlist_view') || 'list';
        function setViewMode(mode) {
            songsContainer.classList.toggle('view-list', mode === 'list');
            songsContainer.classList.toggle('view-grid', mode === 'grid');
            viewButtons.forEach((b) => {
                b.classList.toggle('active', b.dataset.viewMode === mode);
            });
            localStorage.setItem('pb_playlist_view', mode);
        }
        setViewMode(savedView);
        viewButtons.forEach((b) => {
            b.addEventListener('click', () => setViewMode(b.dataset.viewMode));
        });

        function syncChipUI() {
            document.querySelectorAll('[data-filter-category]').forEach((chip) => {
                const val = chip.dataset.filterCategory;
                if (val === 'ALL') {
                    chip.classList.toggle('active', state.categories.length === 0);
                } else {
                    chip.classList.toggle('active', state.categories.includes(val));
                }
            });
            document.querySelectorAll('[data-filter-status]').forEach((chip) => {
                chip.classList.toggle('active', chip.dataset.filterStatus === state.status);
            });
            const sheetsChip = document.querySelector('[data-filter-toggle="hasSheets"]');
            if (sheetsChip) sheetsChip.classList.toggle('active', state.hasSheets);
            const setlistChip = document.querySelector('[data-filter-toggle="setlistOnly"]');
            if (setlistChip) setlistChip.classList.toggle('active', state.setlistOnly);

            if (searchInput && searchInput.value !== state.q) {
                searchInput.value = state.q;
            }
            if (searchClear) {
                searchClear.classList.toggle('visible', state.q.length > 0);
            }
            if (sortSelect) {
                sortSelect.value = state.sort;
            }
        }

        function sortItems() {
            const items = Array.from(songsContainer.querySelectorAll('.song-item'));
            items.sort((a, b) => {
                if (state.sort === 'title') {
                    return (a.dataset.title || '').localeCompare(b.dataset.title || '', 'ko');
                }
                if (state.sort === 'artist') {
                    const cmp = (a.dataset.artist || '').localeCompare(b.dataset.artist || '', 'ko');
                    return cmp !== 0 ? cmp : (a.dataset.title || '').localeCompare(b.dataset.title || '', 'ko');
                }
                if (state.sort === 'updated') {
                    return Number(b.dataset.updated || 0) - Number(a.dataset.updated || 0);
                }
                // default: number ascending (nulls last)
                const numA = a.dataset.number ? Number(a.dataset.number) : Number.MAX_SAFE_INTEGER;
                const numB = b.dataset.number ? Number(b.dataset.number) : Number.MAX_SAFE_INTEGER;
                if (numA !== numB) return numA - numB;
                return (a.dataset.title || '').localeCompare(b.dataset.title || '', 'ko');
            });
            const frag = document.createDocumentFragment();
            items.forEach((item) => frag.appendChild(item));
            songsContainer.appendChild(frag);
        }

        function matchesCategory(itemPartsCsv, selectedCats) {
            if (!selectedCats.length) return true;
            const itemParts = (itemPartsCsv || '')
                .split(',')
                .map((p) => p.trim())
                .filter(Boolean);
            return selectedCats.every((part) => itemParts.includes(part));
        }

        function applyFilters() {
            syncChipUI();
            const query = state.q.toLowerCase();
            const items = songsContainer.querySelectorAll('.song-item');
            let visible = 0;

            items.forEach((item) => {
                const title = (item.dataset.title || '').toLowerCase();
                const artist = (item.dataset.artist || '').toLowerCase();
                const catParts = item.dataset.categoryParts || item.dataset.category || '';
                const status = item.dataset.status || '';
                const sheetCount = Number(item.dataset.sheets || 0);
                const isSetlist = item.dataset.setlist === '1';

                let show = true;
                if (query && !title.includes(query) && !artist.includes(query)) show = false;
                if (show && !matchesCategory(catParts, state.categories)) show = false;
                if (show && state.status !== 'ALL' && status !== state.status) show = false;
                if (show && state.hasSheets && sheetCount === 0) show = false;
                if (show && state.setlistOnly && !isSetlist) show = false;

                item.classList.toggle('hidden-by-filter', !show);
                if (show) visible += 1;
            });

            if (visibleCountEl) visibleCountEl.textContent = visible;
            if (emptyState) emptyState.classList.toggle('visible', visible === 0);

            if (typeof window.__syncBulkUI === 'function') {
                window.__syncBulkUI();
            }

            // Sync URL query params cleanly
            const params = new URLSearchParams();
            if (state.q) params.set('q', state.q);
            if (state.categories.length > 0) params.set('category', state.categories.join(','));
            if (state.status !== 'ALL') params.set('status', state.status);
            if (state.hasSheets) params.set('has_sheets', '1');
            if (state.setlistOnly) params.set('setlist', '1');
            if (state.sort !== 'number') params.set('sort', state.sort);
            const qs = params.toString();
            const newUrl = qs ? `${window.location.pathname}?${qs}` : window.location.pathname;
            window.history.replaceState(null, '', newUrl);
        }

        window.__applyPlaylistFilters = applyFilters;

        if (searchInput) {
            searchInput.addEventListener('input', () => {
                state.q = searchInput.value.trim();
                applyFilters();
            });
        }

        if (searchClear) {
            searchClear.addEventListener('click', () => {
                state.q = '';
                if (searchInput) {
                    searchInput.value = '';
                    searchInput.focus();
                }
                applyFilters();
            });
        }

        if (sortSelect) {
            sortSelect.addEventListener('change', () => {
                state.sort = sortSelect.value;
                sortItems();
                applyFilters();
            });
        }

        document.querySelectorAll('[data-filter-category]').forEach((chip) => {
            chip.addEventListener('click', () => {
                const val = chip.dataset.filterCategory;
                if (val === 'ALL') {
                    state.categories = [];
                } else if (state.categories.includes(val)) {
                    state.categories = state.categories.filter((c) => c !== val);
                } else {
                    state.categories = [...state.categories, val];
                }
                applyFilters();
            });
        });

        document.querySelectorAll('[data-filter-status]').forEach((chip) => {
            chip.addEventListener('click', () => {
                const val = chip.dataset.filterStatus;
                state.status = state.status === val ? 'ALL' : val;
                applyFilters();
            });
        });

        document.querySelectorAll('[data-filter-toggle]').forEach((chip) => {
            chip.addEventListener('click', () => {
                const key = chip.dataset.filterToggle;
                state[key] = !state[key];
                applyFilters();
            });
        });

        // Stat card quick filters
        document.querySelectorAll('[data-stat-shortcut]').forEach((card) => {
            card.addEventListener('click', () => {
                const action = card.dataset.statShortcut;
                state.categories = [];
                state.status = 'ALL';
                state.hasSheets = false;
                state.setlistOnly = false;
                if (action === 'sheets') state.hasSheets = true;
                if (action === 'ready') state.status = 'READY';
                if (action === 'setlist') state.setlistOnly = true;
                applyFilters();
            });
        });

        if (resetFiltersBtn) {
            resetFiltersBtn.addEventListener('click', () => {
                state.q = '';
                state.categories = [];
                state.status = 'ALL';
                state.hasSheets = false;
                state.setlistOnly = false;
                state.sort = 'number';
                sortItems();
                applyFilters();
            });
        }

        sortItems();
        applyFilters();

        /* ------------------------------------------------------------------
           3-B. Bulk Selection & Floating Bulk Action Bar (Admin Only)
           ------------------------------------------------------------------ */
        const bulkBar = document.getElementById('bulk-action-bar');
        const selectAllCb = document.getElementById('select-all-visible');
        const selectAllTopBtn = document.getElementById('bulk-select-all-top-btn');
        const selectAllFloatingBtn = document.getElementById('bulk-select-all-floating-btn');
        const invertBtn = document.getElementById('bulk-invert-btn');
        const clearTopBtn = document.getElementById('bulk-clear-top-btn');
        const selectBarStatus = document.getElementById('select-bar-status');
        const bulkCountEl = document.getElementById('bulk-selected-count');
        const bulkStatusSelect = document.getElementById('bulk-status-select');
        const bulkCategorySelect = document.getElementById('bulk-category-select');
        const bulkSetlistSelect = document.getElementById('bulk-setlist-select');
        const bulkApplyBtn = document.getElementById('bulk-apply-btn');
        const bulkClearBtn = document.getElementById('bulk-clear-btn');

        if (bulkBar) {
            let lastClickedSongCb = null;

            function getAllCheckboxes() {
                return Array.from(songsContainer.querySelectorAll('.song-select-cb'));
            }

            function getVisibleCheckboxes() {
                return Array.from(
                    songsContainer.querySelectorAll('.song-item:not(.hidden-by-filter) .song-select-cb')
                );
            }

            function getCheckedCheckboxes() {
                return Array.from(songsContainer.querySelectorAll('.song-select-cb:checked'));
            }

            function syncBulkUI() {
                const allCbs = getAllCheckboxes();
                allCbs.forEach((cb) => {
                    const row = cb.closest('.song-item');
                    if (row) row.classList.toggle('selected', cb.checked);
                });

                const checked = getCheckedCheckboxes();
                const visibleCbs = getVisibleCheckboxes();
                const visibleCheckedCount = visibleCbs.filter((cb) => cb.checked).length;
                const allVisibleChecked = visibleCbs.length > 0 && visibleCheckedCount === visibleCbs.length;

                if (selectAllCb) {
                    if (visibleCbs.length === 0) {
                        selectAllCb.checked = false;
                        selectAllCb.indeterminate = false;
                    } else if (allVisibleChecked) {
                        selectAllCb.checked = true;
                        selectAllCb.indeterminate = false;
                    } else if (visibleCheckedCount > 0) {
                        selectAllCb.checked = false;
                        selectAllCb.indeterminate = true;
                    } else {
                        selectAllCb.checked = false;
                        selectAllCb.indeterminate = false;
                    }
                }

                const toggleLabel = allVisibleChecked ? '전체 해제' : '전체 선택';
                if (selectAllTopBtn) {
                    selectAllTopBtn.textContent = toggleLabel;
                    selectAllTopBtn.disabled = visibleCbs.length === 0;
                }
                if (selectAllFloatingBtn) {
                    selectAllFloatingBtn.textContent = toggleLabel;
                    selectAllFloatingBtn.disabled = visibleCbs.length === 0;
                }
                if (invertBtn) {
                    invertBtn.disabled = visibleCbs.length === 0;
                }
                if (clearTopBtn) {
                    clearTopBtn.disabled = checked.length === 0;
                }

                if (bulkCountEl) bulkCountEl.textContent = checked.length;
                if (selectBarStatus) {
                    selectBarStatus.textContent =
                        checked.length > 0
                            ? `${checked.length}곡이 선택되었습니다. 하단 바에서 일괄 변경을 적용하세요. (Shift+클릭 범위 선택)`
                            : '여러 곡을 체크해 상태·카테고리·셋리스트를 일괄 변경할 수 있습니다. (Shift+클릭 범위 선택)';
                }

                const isOpen = checked.length > 0;
                bulkBar.classList.toggle('open', isOpen);
                bulkBar.setAttribute('aria-hidden', String(!isOpen));
            }

            function toggleSelectAllVisible() {
                const visibleCbs = getVisibleCheckboxes();
                if (!visibleCbs.length) return;
                const allChecked = visibleCbs.every((cb) => cb.checked);
                visibleCbs.forEach((cb) => {
                    cb.checked = !allChecked;
                });
                syncBulkUI();
            }

            function clearAllSelectedSongs() {
                getAllCheckboxes().forEach((cb) => {
                    cb.checked = false;
                });
                lastClickedSongCb = null;
                if (bulkStatusSelect) bulkStatusSelect.value = '';
                if (bulkCategorySelect) bulkCategorySelect.value = '';
                if (bulkSetlistSelect) bulkSetlistSelect.value = '';
                syncBulkUI();
            }

            window.__syncBulkUI = syncBulkUI;

            songsContainer.addEventListener('click', (e) => {
                const cb = e.target.closest('.song-select-cb');
                if (!cb) return;
                if (e.shiftKey && lastClickedSongCb && lastClickedSongCb !== cb) {
                    const visibleCbs = getVisibleCheckboxes();
                    const start = visibleCbs.indexOf(lastClickedSongCb);
                    const end = visibleCbs.indexOf(cb);
                    if (start !== -1 && end !== -1) {
                        const [lo, hi] = start < end ? [start, end] : [end, start];
                        const targetState = cb.checked;
                        for (let i = lo; i <= hi; i += 1) {
                            visibleCbs[i].checked = targetState;
                        }
                    }
                }
                lastClickedSongCb = cb;
                syncBulkUI();
            });

            songsContainer.addEventListener('change', (e) => {
                if (e.target.classList.contains('song-select-cb')) {
                    syncBulkUI();
                }
            });

            if (selectAllCb) {
                selectAllCb.addEventListener('change', () => {
                    const shouldCheck = selectAllCb.checked;
                    getVisibleCheckboxes().forEach((cb) => {
                        cb.checked = shouldCheck;
                    });
                    syncBulkUI();
                });
            }

            if (selectAllTopBtn) {
                selectAllTopBtn.addEventListener('click', toggleSelectAllVisible);
            }

            if (selectAllFloatingBtn) {
                selectAllFloatingBtn.addEventListener('click', toggleSelectAllVisible);
            }

            if (invertBtn) {
                invertBtn.addEventListener('click', () => {
                    getVisibleCheckboxes().forEach((cb) => {
                        cb.checked = !cb.checked;
                    });
                    syncBulkUI();
                });
            }

            if (clearTopBtn) {
                clearTopBtn.addEventListener('click', clearAllSelectedSongs);
            }

            if (bulkClearBtn) {
                bulkClearBtn.addEventListener('click', clearAllSelectedSongs);
            }

            if (bulkApplyBtn) {
                bulkApplyBtn.addEventListener('click', async () => {
                    const checked = getCheckedCheckboxes();
                    if (!checked.length) {
                        showToast('먼저 변경할 곡을 선택해 주세요.', 'amber');
                        return;
                    }

                    const status = bulkStatusSelect ? bulkStatusSelect.value : '';
                    const category = bulkCategorySelect ? bulkCategorySelect.value : '';
                    const setlist = bulkSetlistSelect ? bulkSetlistSelect.value : '';

                    if (!status && !category && !setlist) {
                        showToast('변경할 연습 상태, 카테고리 또는 셋리스트 옵션을 선택해 주세요.', 'amber');
                        return;
                    }

                    const songIds = checked.map((cb) => Number(cb.value));
                    const url = bulkBar.dataset.bulkUrl;
                    bulkApplyBtn.disabled = true;

                    try {
                        const resp = await fetch(url, {
                            method: 'POST',
                            headers: {
                                'Content-Type': 'application/json',
                                'X-CSRFToken': getCsrfToken(),
                                'X-Requested-With': 'XMLHttpRequest',
                            },
                            body: JSON.stringify({
                                song_ids: songIds,
                                status,
                                category,
                                setlist,
                            }),
                        });
                        const data = await resp.json();
                        if (!resp.ok || !data.ok) {
                            throw new Error(data.error || '일괄 변경 중 오류가 발생했습니다.');
                        }

                        const applied = data.applied || {};
                        (data.song_ids || []).forEach((id) => {
                            const row = songsContainer.querySelector(`.song-item[data-song-id="${id}"]`);
                            if (!row) return;

                            if (applied.status) {
                                row.dataset.status = applied.status;
                                const statusBadge = row.querySelector('[data-badge-status]');
                                if (statusBadge) {
                                    statusBadge.className = `badge badge-status-${applied.status}`;
                                    statusBadge.textContent = applied.status_display;
                                }
                            }

                            if (applied.category) {
                                row.dataset.category = applied.category;
                                if (applied.category_parts) {
                                    row.dataset.categoryParts = applied.category_parts;
                                }
                                const catGroup = row.querySelector('[data-badge-category-group]');
                                if (catGroup && Array.isArray(applied.category_badges)) {
                                    catGroup.innerHTML = '';
                                    applied.category_badges.forEach((b) => {
                                        const span = document.createElement('span');
                                        span.className = `badge badge-cat-${b.code}`;
                                        span.textContent = b.label;
                                        catGroup.appendChild(span);
                                    });
                                }
                            }

                            if (typeof applied.is_setlist === 'boolean') {
                                row.dataset.setlist = applied.is_setlist ? '1' : '0';
                                const starBtn = row.querySelector('[data-toggle-setlist]');
                                if (starBtn) {
                                    starBtn.classList.toggle('active', applied.is_setlist);
                                    starBtn.setAttribute('aria-pressed', String(applied.is_setlist));
                                    starBtn.title = applied.is_setlist ? '셋리스트에서 제거' : '셋리스트에 추가';
                                }
                            }

                            if (applied.updated_ts) {
                                row.dataset.updated = String(applied.updated_ts);
                            }

                            const cb = row.querySelector('.song-select-cb');
                            if (cb) cb.checked = false;
                        });

                        // Update top summary statistics bar immediately
                        if (data.stats) {
                            const totalEl = document.getElementById('stat-total-count');
                            const sheetsEl = document.getElementById('stat-sheets-count');
                            const readyEl = document.getElementById('stat-ready-count');
                            const setlistEl = document.getElementById('stat-setlist-count');
                            if (totalEl) totalEl.textContent = data.stats.total;
                            if (sheetsEl) sheetsEl.textContent = data.stats.with_sheets;
                            if (readyEl) readyEl.textContent = data.stats.ready;
                            if (setlistEl) setlistEl.textContent = data.stats.setlist;
                        }

                        if (bulkStatusSelect) bulkStatusSelect.value = '';
                        if (bulkCategorySelect) bulkCategorySelect.value = '';
                        if (bulkSetlistSelect) bulkSetlistSelect.value = '';

                        sortItems();
                        applyFilters();
                        syncBulkUI();
                        showToast(data.message || `${data.updated_count}곡이 일괄 변경되었습니다.`);
                    } catch (err) {
                        showToast(err.message || '일괄 변경 실패', 'error');
                    } finally {
                        bulkApplyBtn.disabled = false;
                    }
                });
            }

            syncBulkUI();
        }
    }

    /* ----------------------------------------------------------------------
       4. Sheet Tabs Switching (Detail page)
       ---------------------------------------------------------------------- */
    const sheetTabs = document.querySelectorAll('[data-sheet-tab]');
    const sheetCards = document.querySelectorAll('[data-sheet-card]');
    if (sheetTabs.length && sheetCards.length) {
        sheetTabs.forEach((tab) => {
            tab.addEventListener('click', () => {
                const target = tab.dataset.sheetTab;
                sheetTabs.forEach((t) => t.classList.toggle('active', t === tab));
                sheetCards.forEach((card) => {
                    const show = target === 'all' || card.dataset.sheetCard === target;
                    card.classList.toggle('hidden-tab', !show);
                });
            });
        });
    }

    /* ----------------------------------------------------------------------
       5. Lightbox (Image Sheets) & Performance Mode (All Sheets Fullscreen)
       ---------------------------------------------------------------------- */
    const sheetDataEl = document.getElementById('song-sheets-data');
    if (sheetDataEl) {
        let allSheets = [];
        try {
            allSheets = JSON.parse(sheetDataEl.textContent || '[]');
        } catch {
            allSheets = [];
        }
        const imageSheets = allSheets.filter((s) => s.is_image);

        // --- Lightbox for Images ---
        const lightbox = document.getElementById('image-lightbox');
        const lbImg = document.getElementById('lb-image');
        const lbTitle = document.getElementById('lb-title');
        const lbCounter = document.getElementById('lb-counter');
        const lbZoomDisplay = document.getElementById('lb-zoom-display');
        const lbPrev = document.getElementById('lb-prev');
        const lbNext = document.getElementById('lb-next');
        let lbIndex = 0;
        let lbZoom = 100;

        function renderLightbox() {
            if (!imageSheets.length || !lbImg) return;
            const item = imageSheets[lbIndex];
            lbImg.src = item.url;
            lbImg.alt = item.label;
            lbImg.style.width = lbZoom === 100 ? '' : `${lbZoom}%`;
            lbImg.style.maxWidth = lbZoom > 100 ? 'none' : '100%';
            if (lbTitle) lbTitle.textContent = item.label;
            if (lbCounter) lbCounter.textContent = `${lbIndex + 1} / ${imageSheets.length}`;
            if (lbZoomDisplay) lbZoomDisplay.textContent = `${lbZoom}%`;
            if (lbPrev) lbPrev.disabled = lbIndex <= 0;
            if (lbNext) lbNext.disabled = lbIndex >= imageSheets.length - 1;
        }

        function openLightboxBySheetId(sheetId) {
            const idx = imageSheets.findIndex((s) => String(s.id) === String(sheetId));
            if (idx === -1 || !lightbox) return;
            lbIndex = idx;
            lbZoom = 100;
            renderLightbox();
            lightbox.classList.add('open');
            document.body.style.overflow = 'hidden';
        }

        function closeLightbox() {
            if (!lightbox) return;
            lightbox.classList.remove('open');
            document.body.style.overflow = '';
        }

        document.querySelectorAll('[data-open-lightbox]').forEach((el) => {
            el.addEventListener('click', () => openLightboxBySheetId(el.dataset.openLightbox));
        });

        const lbCloseBtn = document.getElementById('lb-close');
        if (lbCloseBtn) lbCloseBtn.addEventListener('click', closeLightbox);
        if (lbPrev) lbPrev.addEventListener('click', () => { if (lbIndex > 0) { lbIndex--; lbZoom = 100; renderLightbox(); } });
        if (lbNext) lbNext.addEventListener('click', () => { if (lbIndex < imageSheets.length - 1) { lbIndex++; lbZoom = 100; renderLightbox(); } });

        const lbZoomIn = document.getElementById('lb-zoom-in');
        const lbZoomOut = document.getElementById('lb-zoom-out');
        const lbZoomReset = document.getElementById('lb-zoom-reset');
        if (lbZoomIn) lbZoomIn.addEventListener('click', () => { lbZoom = Math.min(260, lbZoom + 20); renderLightbox(); });
        if (lbZoomOut) lbZoomOut.addEventListener('click', () => { lbZoom = Math.max(40, lbZoom - 20); renderLightbox(); });
        if (lbZoomReset) lbZoomReset.addEventListener('click', () => { lbZoom = 100; renderLightbox(); });

        // --- Performance Mode (Fullscreen Focus Viewer for All Sheets) ---
        const perfModal = document.getElementById('performance-modal');
        const perfStage = document.getElementById('perf-stage');
        const perfSelect = document.getElementById('perf-sheet-select');
        const perfCounter = document.getElementById('perf-counter');
        const perfPrev = document.getElementById('perf-prev');
        const perfNext = document.getElementById('perf-next');
        const perfZoomGroup = document.getElementById('perf-zoom-group');
        const perfZoomDisplay = document.getElementById('perf-zoom-display');
        let perfIndex = 0;
        let perfZoom = 100;

        function renderPerfSheet() {
            if (!allSheets.length || !perfStage) return;
            const sheet = allSheets[perfIndex];
            perfStage.innerHTML = '';

            if (sheet.is_image) {
                const img = document.createElement('img');
                img.src = sheet.url;
                img.alt = sheet.label;
                img.style.width = perfZoom === 100 ? '' : `${perfZoom}%`;
                img.style.maxWidth = perfZoom > 100 ? 'none' : '100%';
                perfStage.appendChild(img);
                if (perfZoomGroup) perfZoomGroup.style.display = 'inline-flex';
            } else if (sheet.is_pdf) {
                const iframe = document.createElement('iframe');
                iframe.src = `${sheet.url}#toolbar=1&view=FitH`;
                iframe.title = sheet.label;
                perfStage.appendChild(iframe);
                if (perfZoomGroup) perfZoomGroup.style.display = 'none';
            }

            if (perfSelect) perfSelect.value = String(perfIndex);
            if (perfCounter) perfCounter.textContent = `${perfIndex + 1} / ${allSheets.length}`;
            if (perfZoomDisplay) perfZoomDisplay.textContent = `${perfZoom}%`;
            if (perfPrev) perfPrev.disabled = perfIndex <= 0;
            if (perfNext) perfNext.disabled = perfIndex >= allSheets.length - 1;
        }

        function openPerformanceMode(startIndex = 0) {
            if (!allSheets.length || !perfModal) {
                showToast('등록된 악보가 없습니다. 먼저 악보를 업로드해 주세요.', 'amber');
                return;
            }
            perfIndex = Math.max(0, Math.min(startIndex, allSheets.length - 1));
            perfZoom = 100;
            perfModal.classList.remove('hud-hidden');
            perfModal.classList.add('open');
            document.body.style.overflow = 'hidden';
            renderPerfSheet();

            if (perfModal.requestFullscreen) {
                perfModal.requestFullscreen().catch(() => {});
            }
        }

        function closePerformanceMode() {
            if (!perfModal) return;
            if (document.fullscreenElement) {
                document.exitFullscreen().catch(() => {});
            }
            perfModal.classList.remove('open', 'hud-hidden');
            document.body.style.overflow = '';
        }

        document.querySelectorAll('[data-open-performance]').forEach((btn) => {
            btn.addEventListener('click', () => {
                const idx = Number(btn.dataset.openPerformance || 0);
                openPerformanceMode(idx);
            });
        });

        const perfClose = document.getElementById('perf-close');
        if (perfClose) perfClose.addEventListener('click', closePerformanceMode);
        if (perfPrev) perfPrev.addEventListener('click', () => { if (perfIndex > 0) { perfIndex--; perfZoom = 100; renderPerfSheet(); } });
        if (perfNext) perfNext.addEventListener('click', () => { if (perfIndex < allSheets.length - 1) { perfIndex++; perfZoom = 100; renderPerfSheet(); } });
        if (perfSelect) {
            perfSelect.addEventListener('change', () => {
                perfIndex = Number(perfSelect.value);
                perfZoom = 100;
                renderPerfSheet();
            });
        }

        const perfZoomIn = document.getElementById('perf-zoom-in');
        const perfZoomOut = document.getElementById('perf-zoom-out');
        const perfZoomReset = document.getElementById('perf-zoom-reset');
        if (perfZoomIn) perfZoomIn.addEventListener('click', () => { perfZoom = Math.min(260, perfZoom + 20); renderPerfSheet(); });
        if (perfZoomOut) perfZoomOut.addEventListener('click', () => { perfZoom = Math.max(40, perfZoom - 20); renderPerfSheet(); });
        if (perfZoomReset) perfZoomReset.addEventListener('click', () => { perfZoom = 100; renderPerfSheet(); });

        const perfToggleHud = document.getElementById('perf-toggle-hud');
        const perfRestoreHud = document.getElementById('perf-restore-hud');
        if (perfToggleHud && perfModal) {
            perfToggleHud.addEventListener('click', () => perfModal.classList.add('hud-hidden'));
        }
        if (perfRestoreHud && perfModal) {
            perfRestoreHud.addEventListener('click', () => perfModal.classList.remove('hud-hidden'));
        }

        // Keyboard shortcuts for Lightbox & Performance Mode
        document.addEventListener('keydown', (e) => {
            if (lightbox && lightbox.classList.contains('open')) {
                if (e.key === 'Escape') closeLightbox();
                else if (e.key === 'ArrowLeft' && lbIndex > 0) { lbIndex--; lbZoom = 100; renderLightbox(); }
                else if (e.key === 'ArrowRight' && lbIndex < imageSheets.length - 1) { lbIndex++; lbZoom = 100; renderLightbox(); }
                else if (e.key === '+' || e.key === '=') { lbZoom = Math.min(260, lbZoom + 20); renderLightbox(); }
                else if (e.key === '-') { lbZoom = Math.max(40, lbZoom - 20); renderLightbox(); }
                else if (e.key === '0') { lbZoom = 100; renderLightbox(); }
            } else if (perfModal && perfModal.classList.contains('open')) {
                if (e.key === 'Escape') closePerformanceMode();
                else if (e.key === 'ArrowLeft' && perfIndex > 0) { perfIndex--; perfZoom = 100; renderPerfSheet(); }
                else if (e.key === 'ArrowRight' && perfIndex < allSheets.length - 1) { perfIndex++; perfZoom = 100; renderPerfSheet(); }
                else if (e.key === '+' || e.key === '=') { perfZoom = Math.min(260, perfZoom + 20); renderPerfSheet(); }
                else if (e.key === '-') { perfZoom = Math.max(40, perfZoom - 20); renderPerfSheet(); }
                else if (e.key === '0') { perfZoom = 100; renderPerfSheet(); }
            }
        });
    }

    /* ----------------------------------------------------------------------
       6. Drag & Drop Multi-File Sheet Uploader (Detail & Form pages)
       ---------------------------------------------------------------------- */
    document.querySelectorAll('[data-dropzone]').forEach((zone) => {
        const input = zone.querySelector('.dropzone-input');
        const listEl = zone.parentElement.querySelector('[data-staged-list]');
        const submitWrap = zone.parentElement.querySelector('[data-staged-submit-wrap]');
        const allowed = ['pdf', 'png', 'jpg', 'jpeg', 'webp'];
        const maxFileSize = 15 * 1024 * 1024;
        let dt = new DataTransfer();

        function cleanStem(filename) {
            const dot = filename.lastIndexOf('.');
            return (dot > 0 ? filename.slice(0, dot) : filename).trim() || '기본 악보';
        }

        function renderStaged() {
            if (!listEl) return;
            listEl.innerHTML = '';
            const files = Array.from(dt.files);
            if (submitWrap) {
                submitWrap.style.display = files.length > 0 ? 'flex' : 'none';
            }

            files.forEach((file, index) => {
                const row = document.createElement('div');
                row.className = 'staged-file-item';

                const ext = (file.name.split('.').pop() || '').toUpperCase();
                const badge = document.createElement('span');
                badge.className = ext === 'PDF' ? 'badge badge-cat-BAND' : 'badge badge-sheet';
                badge.textContent = ext;

                const nameEl = document.createElement('span');
                nameEl.className = 'staged-file-name';
                nameEl.textContent = `${file.name} (${(file.size / 1024).toFixed(0)} KB)`;

                const labelInput = document.createElement('input');
                labelInput.type = 'text';
                labelInput.name = zone.dataset.labelField || 'sheet_labels';
                labelInput.className = 'form-input form-input-sm';
                labelInput.value = cleanStem(file.name);
                labelInput.placeholder = '악보 라벨 (예: 피아노 솔로)';

                const removeBtn = document.createElement('button');
                removeBtn.type = 'button';
                removeBtn.className = 'btn btn-ghost btn-sm';
                removeBtn.textContent = '제외';
                removeBtn.addEventListener('click', () => {
                    const nextDt = new DataTransfer();
                    Array.from(dt.files).forEach((f, i) => {
                        if (i !== index) nextDt.items.add(f);
                    });
                    dt = nextDt;
                    input.files = dt.files;
                    renderStaged();
                });

                row.append(badge, nameEl, labelInput, removeBtn);
                listEl.appendChild(row);
            });
        }

        function addFiles(fileList) {
            let rejectedExt = 0;
            let rejectedSize = 0;
            Array.from(fileList).forEach((file) => {
                const ext = (file.name.split('.').pop() || '').toLowerCase();
                if (!allowed.includes(ext)) {
                    rejectedExt += 1;
                    return;
                }
                if (file.size > maxFileSize) {
                    rejectedSize += 1;
                    return;
                }
                dt.items.add(file);
            });
            input.files = dt.files;
            renderStaged();
            if (rejectedExt > 0) {
                showToast('지원하지 않는 파일 형식입니다. PDF, PNG, JPG, JPEG, WEBP 파일만 업로드할 수 있습니다.', 'error');
            }
            if (rejectedSize > 0) {
                showToast('파일 용량은 최대 15MB 이하만 업로드할 수 있습니다.', 'error');
            }
        }

        zone.addEventListener('click', () => input && input.click());
        zone.addEventListener('dragover', (e) => {
            e.preventDefault();
            zone.classList.add('drag-over');
        });
        zone.addEventListener('dragleave', () => zone.classList.remove('drag-over'));
        zone.addEventListener('drop', (e) => {
            e.preventDefault();
            zone.classList.remove('drag-over');
            if (e.dataTransfer && e.dataTransfer.files.length) {
                addFiles(e.dataTransfer.files);
            }
        });
        if (input) {
            input.addEventListener('change', () => {
                if (input.files && input.files.length) {
                    addFiles(input.files);
                }
            });
        }
    });

    /* ----------------------------------------------------------------------
       7. AJAX Inline Sheet Update & Delete (Edit & Detail pages)
       ---------------------------------------------------------------------- */
    document.addEventListener('click', async (event) => {
        const saveBtn = event.target.closest('[data-sheet-save]');
        if (saveBtn) {
            const row = saveBtn.closest('[data-sheet-manage-row]');
            if (!row) return;
            const url = saveBtn.dataset.sheetSave;
            const labelInput = row.querySelector('[data-sheet-label-input]');
            const orderInput = row.querySelector('[data-sheet-order-input]');
            saveBtn.disabled = true;

            try {
                const resp = await fetch(url, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': getCsrfToken(),
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                    body: JSON.stringify({
                        label: labelInput ? labelInput.value : '',
                        order: orderInput ? orderInput.value : 1,
                    }),
                });
                const data = await resp.json();
                if (!resp.ok || !data.ok) {
                    throw new Error(data.error || '악보 수정 실패');
                }
                showToast(`"${data.sheet.label}" 악보가 저장되었습니다.`);
                if (row.dataset.reloadOnSave === '1') {
                    setTimeout(() => window.location.reload(), 450);
                }
            } catch (err) {
                showToast(err.message || '수정 중 오류가 발생했습니다.', 'error');
            } finally {
                saveBtn.disabled = false;
            }
            return;
        }

        const delBtn = event.target.closest('[data-sheet-delete]');
        if (delBtn) {
            const row = delBtn.closest('[data-sheet-manage-row]');
            const label = delBtn.dataset.sheetName || '이 악보';
            if (!window.confirm(`"${label}" 악보를 삭제하시겠습니까?`)) return;

            delBtn.disabled = true;
            try {
                const resp = await fetch(delBtn.dataset.sheetDelete, {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': getCsrfToken(),
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                });
                const data = await resp.json();
                if (!resp.ok || !data.ok) {
                    throw new Error(data.error || '악보 삭제 실패');
                }
                showToast(`"${label}" 악보가 삭제되었습니다.`);
                if (row && row.dataset.reloadOnSave === '1') {
                    setTimeout(() => window.location.reload(), 350);
                } else if (row) {
                    row.remove();
                }
            } catch (err) {
                showToast(err.message || '삭제 중 오류가 발생했습니다.', 'error');
                delBtn.disabled = false;
            }
        }
    });

    /* ----------------------------------------------------------------------
       7-B. Registered Sheet Music Select-All & Bulk Delete (Detail & Edit pages)
       ---------------------------------------------------------------------- */
    document.querySelectorAll('[data-sheet-manager]').forEach((manager) => {
        const selectAll = manager.querySelector('[data-sheet-select-all]');
        const countEl = manager.querySelector('[data-sheet-selected-count]');
        const totalEl = manager.querySelector('[data-sheet-total-count]');
        const bulkDeleteBtn = manager.querySelector('[data-sheet-bulk-delete]');
        const bulkDeleteUrl = manager.dataset.bulkDeleteUrl;
        const reloadOnBulk = manager.dataset.reloadOnBulk === '1';

        function getSheetCbs() {
            return Array.from(manager.querySelectorAll('[data-sheet-select-cb]'));
        }

        function syncSheetSelection() {
            const cbs = getSheetCbs();
            let checkedCount = 0;
            cbs.forEach((cb) => {
                if (cb.checked) checkedCount += 1;
                const row = cb.closest('[data-sheet-manage-row]');
                if (row) row.classList.toggle('selected', cb.checked);
            });

            if (selectAll) {
                if (cbs.length === 0) {
                    selectAll.checked = false;
                    selectAll.indeterminate = false;
                    selectAll.disabled = true;
                } else if (checkedCount === cbs.length) {
                    selectAll.checked = true;
                    selectAll.indeterminate = false;
                    selectAll.disabled = false;
                } else if (checkedCount > 0) {
                    selectAll.checked = false;
                    selectAll.indeterminate = true;
                    selectAll.disabled = false;
                } else {
                    selectAll.checked = false;
                    selectAll.indeterminate = false;
                    selectAll.disabled = false;
                }
            }

            if (countEl) countEl.textContent = `${checkedCount}개 선택됨`;
            if (totalEl) totalEl.textContent = String(cbs.length);
            if (bulkDeleteBtn) bulkDeleteBtn.disabled = checkedCount === 0;
        }

        manager.addEventListener('change', (e) => {
            if (e.target.matches('[data-sheet-select-all]')) {
                const shouldCheck = e.target.checked;
                getSheetCbs().forEach((cb) => {
                    cb.checked = shouldCheck;
                });
                syncSheetSelection();
            } else if (e.target.matches('[data-sheet-select-cb]')) {
                syncSheetSelection();
            }
        });

        manager.addEventListener('click', (e) => {
            if (e.target.closest('[data-sheet-delete]')) {
                setTimeout(syncSheetSelection, 450);
            }
        });

        if (bulkDeleteBtn && bulkDeleteUrl) {
            bulkDeleteBtn.addEventListener('click', async () => {
                const checkedCbs = getSheetCbs().filter((cb) => cb.checked);
                if (!checkedCbs.length) return;
                if (!window.confirm(`선택한 악보 ${checkedCbs.length}개를 삭제하시겠습니까?`)) return;

                bulkDeleteBtn.disabled = true;
                const sheetIds = checkedCbs.map((cb) => Number(cb.value));

                try {
                    const resp = await fetch(bulkDeleteUrl, {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'X-CSRFToken': getCsrfToken(),
                            'X-Requested-With': 'XMLHttpRequest',
                        },
                        body: JSON.stringify({ sheet_ids: sheetIds }),
                    });
                    const data = await resp.json();
                    if (!resp.ok || !data.ok) {
                        throw new Error(data.error || '악보 일괄 삭제 실패');
                    }

                    showToast(data.message || `선택한 악보 ${data.deleted_count}개가 삭제되었습니다.`);
                    if (reloadOnBulk) {
                        setTimeout(() => window.location.reload(), 350);
                    } else {
                        const deletedSet = new Set((data.deleted_ids || []).map(String));
                        getSheetCbs().forEach((cb) => {
                            if (deletedSet.has(String(cb.value))) {
                                const row = cb.closest('[data-sheet-manage-row]');
                                if (row) row.remove();
                            }
                        });
                        syncSheetSelection();
                        if (getSheetCbs().length === 0) {
                            manager.remove();
                        }
                    }
                } catch (err) {
                    showToast(err.message || '일괄 삭제 중 오류가 발생했습니다.', 'error');
                    syncSheetSelection();
                }
            });
        }

        syncSheetSelection();
    });

    /* ----------------------------------------------------------------------
       8. Song Delete Confirmation Modal (Detail page)
       ---------------------------------------------------------------------- */
    const openDeleteModalBtn = document.getElementById('open-delete-song-modal');
    const deleteBackdrop = document.getElementById('delete-song-backdrop');
    const cancelDeleteBtn = document.getElementById('cancel-delete-song');
    if (openDeleteModalBtn && deleteBackdrop) {
        openDeleteModalBtn.addEventListener('click', () => deleteBackdrop.classList.add('open'));
        if (cancelDeleteBtn) {
            cancelDeleteBtn.addEventListener('click', () => deleteBackdrop.classList.remove('open'));
        }
        deleteBackdrop.addEventListener('click', (e) => {
            if (e.target === deleteBackdrop) deleteBackdrop.classList.remove('open');
        });
    }
})();
