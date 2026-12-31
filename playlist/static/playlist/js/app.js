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
                isSetlist ? '셋리스트에 추가되었습니다.' : '셋리스트에서 제외되었습니다.',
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
        const sheetsChip = document.querySelector('[data-filter-toggle="hasSheets"]');
        const init = songsContainer.dataset;
        const genre = (init.initGenre || '').trim().toUpperCase();
        const status = (init.initStatus || '').trim().toUpperCase();
        const sort = (init.initSort || '').trim().toLowerCase();
        const parts = (init.initCategory || '').toUpperCase().split(',').map((part) => part.trim());

        function canonicalParts(selected) {
            return validParts.filter((part) => selected.includes(part));
        }

        const state = {
            q: (init.initQ || '').trim(),
            genre: ['KPOP', 'JPOP', 'POP', 'OTHER', 'UNSET'].includes(genre) ? genre : 'ALL',
            categories: canonicalParts(parts),
            status: ['READY', 'PRACTICING', 'PLANNED'].includes(status) ? status : 'ALL',
            hasSheets: Boolean(sheetsChip) && init.initHasSheets === '1',
            setlistOnly: init.initSetlist === '1',
            sort: ['number', 'title', 'artist', 'updated'].includes(sort) ? sort : 'number',
        };
        const isServerFiltered = init.serverFiltered === '1';
        const initialServerQ = isServerFiltered ? state.q.toLowerCase() : '';
        const SONG_NUMBER_QUERY_RE = /^#?\s*([0-9]+)\s*번?$/;
        const MAX_PG_INT32 = 2147483647;
        function parseSongNumberQuery(raw) {
            const match = String(raw || '').trim().match(SONG_NUMBER_QUERY_RE);
            if (!match) return null;
            const num = Number(match[1]);
            if (Number.isSafeInteger(num) && num >= 0 && num <= MAX_PG_INT32) {
                return num;
            }
            return null;
        }
        const initialServerNum = parseSongNumberQuery(initialServerQ);
        let searchTimer = null;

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
            document.querySelectorAll('[data-filter-genre]').forEach((chip) => {
                chip.classList.toggle('active', chip.dataset.filterGenre === state.genre);
            });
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
            if (sheetsChip) sheetsChip.classList.toggle('active', state.hasSheets);
            const setlistChip = document.querySelector('[data-filter-toggle="setlistOnly"]');
            if (setlistChip) setlistChip.classList.toggle('active', state.setlistOnly);

            if (searchInput && searchInput.value.trim() !== state.q) {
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
            const parsedNumber = parseSongNumberQuery(state.q);
            const byTitle = (a, b) => (a.dataset.title || '').localeCompare(b.dataset.title || '', 'ko');
            items.sort((a, b) => {
                if (parsedNumber !== null) {
                    const exactA = a.dataset.number !== '' && Number(a.dataset.number) === parsedNumber ? 0 : 1;
                    const exactB = b.dataset.number !== '' && Number(b.dataset.number) === parsedNumber ? 0 : 1;
                    if (exactA !== exactB) return exactA - exactB;
                }
                const byId = Number(a.dataset.songId || 0) - Number(b.dataset.songId || 0);
                if (state.sort === 'title') {
                    return byTitle(a, b) || byId;
                }
                if (state.sort === 'artist') {
                    const cmp = (a.dataset.artist || '').localeCompare(b.dataset.artist || '', 'ko');
                    return cmp || byTitle(a, b) || byId;
                }
                if (state.sort === 'updated') {
                    return Number(b.dataset.updated || 0) - Number(a.dataset.updated || 0) || byId;
                }
                // default: number ascending (nulls last)
                const numA = a.dataset.number !== '' ? Number(a.dataset.number) : Infinity;
                const numB = b.dataset.number !== '' ? Number(b.dataset.number) : Infinity;
                return numA - numB || byTitle(a, b) || byId;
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

        function matchesGenre(itemGenre, selectedGenre) {
            if (!selectedGenre || selectedGenre === 'ALL') return true;
            if (selectedGenre === 'UNSET') return !itemGenre;
            return itemGenre === selectedGenre;
        }

        window.__getPlaylistFilterParams = function () {
            const params = new URLSearchParams();
            if (state.q) params.set('q', state.q);
            if (state.genre && state.genre !== 'ALL') params.set('genre', state.genre);
            if (state.categories.length > 0) params.set('category', state.categories.join(','));
            if (state.status !== 'ALL') params.set('status', state.status);
            if (state.hasSheets) params.set('has_sheets', '1');
            if (state.setlistOnly) params.set('setlist', '1');
            return params;
        };

        function playlistUrl() {
            const params = window.__getPlaylistFilterParams();
            if (state.sort !== 'number') params.set('sort', state.sort);
            const qs = params.toString();
            const { pathname, hash } = window.location;
            return pathname + (qs ? '?' + qs : '') + hash;
        }

        function applyFilters() {
            // A pending search needs rows outside this page, even if the sort changes.
            if (searchTimer !== null) return;
            syncChipUI();
            sortItems();
            const query = state.q.toLowerCase();
            const parsedNumber = parseSongNumberQuery(state.q);
            const items = songsContainer.querySelectorAll('.song-item');
            let visible = 0;

            items.forEach((item) => {
                const title = (item.dataset.title || '').toLowerCase();
                const artist = (item.dataset.artist || '').toLowerCase();
                const numStr = item.dataset.number || '';
                const genre = (item.dataset.genre || '').toUpperCase();
                const catParts = item.dataset.categoryParts || item.dataset.category || '';
                const status = item.dataset.status || '';
                const sheetCount = Number(item.dataset.sheets || 0);
                const isSetlist = item.dataset.setlist === '1';

                let show = true;
                if (query) {
                    const matchesText = title.includes(query) || artist.includes(query);
                    const matchesNumber = parsedNumber !== null && numStr !== '' && Number(numStr) === parsedNumber;
                    if (!matchesText && !matchesNumber) show = false;
                }
                if (show && !matchesGenre(genre, state.genre)) show = false;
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
            const newUrl = playlistUrl();
            const { pathname, search, hash } = window.location;
            if (newUrl !== pathname + search + hash) {
                window.history.replaceState(null, '', newUrl);
            }
        }

        function cancelSearchReload() {
            if (searchTimer !== null) {
                clearTimeout(searchTimer);
                searchTimer = null;
            }
        }

        function applyOrReloadFilters() {
            cancelSearchReload();
            if (isServerFiltered) {
                window.location.href = playlistUrl();
                return;
            }
            applyFilters();
        }

        window.__applyPlaylistFilters = applyFilters;

        if (searchInput) {
            searchInput.addEventListener('input', () => {
                cancelSearchReload();
                state.q = searchInput.value.trim();
                const nextNum = parseSongNumberQuery(state.q);
                // Only refinements of the original server query are complete in the DOM.
                if (
                    initialServerQ
                    && (
                        !state.q.toLowerCase().includes(initialServerQ)
                        || (nextNum !== null && nextNum !== initialServerNum)
                    )
                ) {
                    searchTimer = setTimeout(applyOrReloadFilters, 300);
                    syncChipUI();
                    return;
                }
                applyFilters();
            });
            searchInput.addEventListener('keydown', (event) => {
                if (event.key === 'Enter' && !event.isComposing && searchTimer !== null) {
                    event.preventDefault();
                    applyOrReloadFilters();
                }
            });
        }

        if (searchClear) {
            searchClear.addEventListener('click', () => {
                state.q = '';
                if (searchInput) {
                    searchInput.value = '';
                    searchInput.focus();
                }
                if (initialServerQ) applyOrReloadFilters();
                else applyFilters();
            });
        }

        if (sortSelect) {
            sortSelect.addEventListener('change', () => {
                state.sort = sortSelect.value;
                applyFilters();
            });
        }

        document.querySelectorAll('[data-filter-genre]').forEach((chip) => {
            chip.addEventListener('click', () => {
                state.genre = chip.dataset.filterGenre;
                applyOrReloadFilters();
            });
        });

        document.querySelectorAll('[data-filter-category]').forEach((chip) => {
            chip.addEventListener('click', () => {
                const val = chip.dataset.filterCategory;
                if (val === 'ALL') {
                    state.categories = [];
                } else if (state.categories.includes(val)) {
                    state.categories = state.categories.filter((c) => c !== val);
                } else {
                    state.categories = canonicalParts([...state.categories, val]);
                }
                applyOrReloadFilters();
            });
        });

        document.querySelectorAll('[data-filter-status]').forEach((chip) => {
            chip.addEventListener('click', () => {
                const val = chip.dataset.filterStatus;
                state.status = state.status === val ? 'ALL' : val;
                applyOrReloadFilters();
            });
        });

        document.querySelectorAll('[data-filter-toggle]').forEach((chip) => {
            chip.addEventListener('click', () => {
                const key = chip.dataset.filterToggle;
                state[key] = !state[key];
                applyOrReloadFilters();
            });
        });

        function clearFilters() {
            state.q = '';
            state.genre = 'ALL';
            state.categories = [];
            state.status = 'ALL';
            state.hasSheets = false;
            state.setlistOnly = false;
        }

        // Stat card quick filters
        document.querySelectorAll('[data-stat-shortcut]').forEach((card) => {
            card.addEventListener('click', () => {
                const action = card.dataset.statShortcut;
                clearFilters();
                if (action === 'sheets' && sheetsChip) state.hasSheets = true;
                if (action === 'ready') state.status = 'READY';
                if (action === 'setlist') state.setlistOnly = true;
                applyOrReloadFilters();
            });
        });

        if (resetFiltersBtn) {
            resetFiltersBtn.addEventListener('click', () => {
                clearFilters();
                state.sort = 'number';
                if (!isServerFiltered) sortItems();
                applyOrReloadFilters();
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
        const bulkGenreSelect = document.getElementById('bulk-genre-select');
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
                if (bulkGenreSelect) bulkGenreSelect.value = '';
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
                    const genre = bulkGenreSelect ? bulkGenreSelect.value : '';
                    const setlist = bulkSetlistSelect ? bulkSetlistSelect.value : '';

                    if (!status && !category && !genre && !setlist) {
                        showToast('변경할 연습 상태, 카테고리, 장르 또는 셋리스트 옵션을 선택해 주세요.', 'amber');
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
                                genre,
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

                            if (typeof applied.genre === 'string') {
                                row.dataset.genre = applied.genre;
                                const genreBadge = row.querySelector('[data-badge-genre]');
                                if (genreBadge) {
                                    if (applied.genre) {
                                        genreBadge.className = `badge badge-genre-${applied.genre}`;
                                        genreBadge.textContent = applied.genre_display;
                                    } else {
                                        genreBadge.className = 'badge badge-genre-empty';
                                        genreBadge.textContent = '';
                                    }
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
                        if (bulkGenreSelect) bulkGenreSelect.value = '';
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
       5. PDF.js Custom Viewer, Lightbox (Images) & Performance Mode (All Sheets)
       ---------------------------------------------------------------------- */
    const PDF_VIEW_MODE_KEY = 'pb_pdf_view_mode';
    const PERF_FIT_MODE_KEY = 'pb_perf_fit_mode';
    const PDFJS_WORKER_SRC = 'https://cdn.jsdelivr.net/npm/pdfjs-dist@3.11.174/build/pdf.worker.min.js';
    if (window.pdfjsLib && window.pdfjsLib.GlobalWorkerOptions) {
        window.pdfjsLib.GlobalWorkerOptions.workerSrc = PDFJS_WORKER_SRC;
    }

    function getSavedPerfFitMode() {
        const saved = localStorage.getItem(PERF_FIT_MODE_KEY);
        return ['fit-page', 'fit-width', 'spread'].includes(saved) ? saved : 'fit-page';
    }

    function getSavedPdfMode() {
        const saved = localStorage.getItem(PDF_VIEW_MODE_KEY);
        return ['single', 'spread', 'vertical'].includes(saved) ? saved : 'single';
    }

    function createPdfViewer(options) {
        const {
            pdfUrl,
            pdfTitle = 'PDF 악보',
            stageWrapEl,
            viewportEl,
            statusEl,
            pageInfoEl,
            zoomDisplayEl,
            modeButtons = [],
            prevButtons = [],
            nextButtons = [],
            initialMode = getSavedPdfMode(),
            initialZoom = 100,
            isPerformance = false,
            fitMode: initialFitMode = 'fit-page',
            handleInternalClicks = true,
            onStateChange = null,
        } = options;

        let pdfDoc = null;
        let numPages = 0;
        let currentPage = 1;
        let mode = ['single', 'spread', 'vertical'].includes(initialMode) ? initialMode : 'single';
        let fitMode = ['fit-page', 'fit-width', 'spread'].includes(initialFitMode) ? initialFitMode : 'fit-page';
        let zoom = initialZoom;
        let renderSeq = 0;
        let destroyed = false;
        let fallbackActive = false;

        if (isPerformance) {
            mode = fitMode === 'spread' ? 'spread' : 'single';
        }

        function emitState() {
            updateControls();
            if (typeof onStateChange === 'function') {
                onStateChange(getState());
            }
        }

        function getState() {
            return { mode, fitMode, currentPage, numPages, zoom, fallbackActive };
        }

        function getPageLabel() {
            if (!numPages) return '- / -';
            if (mode === 'spread') {
                const endPage = Math.min(currentPage + 1, numPages);
                return endPage > currentPage
                    ? `${currentPage}-${endPage} / ${numPages}`
                    : `${currentPage} / ${numPages}`;
            }
            if (mode === 'vertical') {
                return `전체 ${numPages}쪽`;
            }
            return `${currentPage} / ${numPages}`;
        }

        function canPrev() {
            return !fallbackActive && numPages > 0 && mode !== 'vertical' && currentPage > 1;
        }

        function canNext() {
            if (fallbackActive || !numPages || mode === 'vertical') return false;
            const step = mode === 'spread' ? 2 : 1;
            return currentPage + step <= numPages;
        }

        function updateControls() {
            if (pageInfoEl) pageInfoEl.textContent = getPageLabel();
            if (zoomDisplayEl) zoomDisplayEl.textContent = `${zoom}%`;

            modeButtons.forEach((btn) => {
                const btnMode = btn.dataset.pdfMode || btn.dataset.perfPdfMode;
                if (btnMode) {
                    btn.classList.toggle('active', btnMode === mode);
                } else if (btn.dataset.perfFitMode) {
                    btn.classList.toggle('active', btn.dataset.perfFitMode === fitMode);
                }
            });

            prevButtons.forEach((btn) => {
                btn.disabled = !canPrev();
            });
            nextButtons.forEach((btn) => {
                btn.disabled = !canNext();
            });

            if (stageWrapEl) {
                stageWrapEl.classList.toggle('mode-single', mode === 'single');
                stageWrapEl.classList.toggle('mode-spread', mode === 'spread');
                stageWrapEl.classList.toggle('mode-vertical', mode === 'vertical');
            }
            if (viewportEl) {
                viewportEl.classList.toggle('mode-single', mode === 'single');
                viewportEl.classList.toggle('mode-spread', mode === 'spread');
                viewportEl.classList.toggle('mode-vertical', mode === 'vertical');
                viewportEl.classList.toggle('is-zoomed', zoom > 100);
            }
        }

        function renderIframeFallback(message) {
            fallbackActive = true;
            if (statusEl) {
                statusEl.textContent = message || '';
                statusEl.classList.toggle('is-error', Boolean(message));
                statusEl.classList.toggle('is-hidden', !message);
            }
            if (viewportEl) {
                viewportEl.innerHTML = '';
                const iframe = document.createElement('iframe');
                iframe.src = `${pdfUrl}#toolbar=1&view=FitH`;
                iframe.className = 'sheet-pdf-iframe';
                iframe.title = pdfTitle;
                viewportEl.appendChild(iframe);
            }
            emitState();
        }

        async function renderPageCanvas(pageNumber, baseWidth, mySeq, maxHeight = null) {
            const page = await pdfDoc.getPage(pageNumber);
            if (destroyed || mySeq !== renderSeq) return null;

            const unscaled = page.getViewport({ scale: 1 });
            let fitScale = Math.max(0.2, baseWidth / unscaled.width);
            if (maxHeight && maxHeight > 0) {
                fitScale = Math.min(fitScale, maxHeight / unscaled.height);
            }
            const displayScale = Math.max(0.2, fitScale * (zoom / 100));
            const dpr = Math.min(window.devicePixelRatio || 1, isPerformance ? 2.5 : 2);

            const cssViewport = page.getViewport({ scale: displayScale });
            const renderViewport = page.getViewport({ scale: displayScale * dpr });

            const frame = document.createElement('div');
            frame.className = 'pdf-page-frame';

            const canvas = document.createElement('canvas');
            canvas.className = 'pdf-page-canvas';
            canvas.width = Math.floor(renderViewport.width);
            canvas.height = Math.floor(renderViewport.height);
            canvas.style.width = `${Math.floor(cssViewport.width)}px`;
            canvas.style.height = `${Math.floor(cssViewport.height)}px`;

            const ctx = canvas.getContext('2d');
            await page.render({ canvasContext: ctx, viewport: renderViewport }).promise;
            if (destroyed || mySeq !== renderSeq) return null;

            frame.appendChild(canvas);
            if (!isPerformance && numPages > 1) {
                const label = document.createElement('span');
                label.className = 'pdf-page-label';
                label.textContent = `${pageNumber} / ${numPages}`;
                frame.appendChild(label);
            }
            return frame;
        }

        async function render() {
            if (!pdfDoc || destroyed || fallbackActive || !viewportEl) return;
            const mySeq = ++renderSeq;
            emitState();

            const vpHeight = (window.visualViewport && window.visualViewport.height) || window.innerHeight || 800;
            const rawWidth = isPerformance
                ? (window.innerWidth || (stageWrapEl && stageWrapEl.clientWidth) || 900)
                : (viewportEl.clientWidth || (stageWrapEl && stageWrapEl.clientWidth) || 900);
            const rawHeight = isPerformance ? vpHeight : null;

            let pagesToRender = [];
            let targetWidth = Math.max(260, rawWidth - (isPerformance ? 0 : 16));
            let maxHeight = null;

            if (isPerformance) {
                if (fitMode === 'spread') {
                    mode = 'spread';
                    if (currentPage % 2 === 0 && currentPage > 1) {
                        currentPage -= 1;
                    }
                    pagesToRender = [currentPage];
                    if (currentPage + 1 <= numPages) {
                        pagesToRender.push(currentPage + 1);
                    }
                    const singleOnly = pagesToRender.length === 1;
                    viewportEl.classList.toggle('single-page-only', singleOnly);
                    targetWidth = singleOnly ? rawWidth : Math.max(160, (rawWidth - 4) / 2);
                    maxHeight = rawHeight;
                } else if (fitMode === 'fit-width') {
                    mode = 'single';
                    pagesToRender = [currentPage];
                    targetWidth = rawWidth;
                    maxHeight = null;
                } else {
                    mode = 'single';
                    pagesToRender = [currentPage];
                    targetWidth = rawWidth;
                    maxHeight = rawHeight;
                }
            } else if (mode === 'single') {
                pagesToRender = [currentPage];
                targetWidth = Math.min(targetWidth, 980);
            } else if (mode === 'spread') {
                if (currentPage % 2 === 0 && currentPage > 1) {
                    currentPage -= 1;
                }
                pagesToRender = [currentPage];
                if (currentPage + 1 <= numPages) {
                    pagesToRender.push(currentPage + 1);
                }
                const singleOnly = pagesToRender.length === 1;
                viewportEl.classList.toggle('single-page-only', singleOnly);
                targetWidth = singleOnly
                    ? Math.min(targetWidth, 980)
                    : Math.max(180, (rawWidth - 28) / 2);
            } else {
                pagesToRender = Array.from({ length: numPages }, (_, idx) => idx + 1);
                targetWidth = Math.min(targetWidth, 980);
            }

            if (statusEl) {
                statusEl.classList.add('is-hidden');
            }
            viewportEl.innerHTML = '';

            try {
                for (const pNum of pagesToRender) {
                    const frame = await renderPageCanvas(pNum, targetWidth, mySeq, maxHeight);
                    if (destroyed || mySeq !== renderSeq) return;
                    if (frame) viewportEl.appendChild(frame);
                }
            } catch (err) {
                if (destroyed || mySeq !== renderSeq) return;
                renderIframeFallback('PDF 페이지 렌더링 중 문제가 발생해 기본 뷰어로 전환했습니다.');
            }
            emitState();
        }

        function setFitMode(nextFitMode) {
            if (!['fit-page', 'fit-width', 'spread'].includes(nextFitMode)) return;
            fitMode = nextFitMode;
            mode = fitMode === 'spread' ? 'spread' : 'single';
            if (mode === 'spread' && currentPage % 2 === 0 && currentPage > 1) {
                currentPage -= 1;
            }
            render();
        }

        function setMode(nextMode) {
            if (!['single', 'spread', 'vertical'].includes(nextMode)) return;
            mode = nextMode;
            localStorage.setItem(PDF_VIEW_MODE_KEY, mode);
            if (mode === 'spread' && currentPage % 2 === 0 && currentPage > 1) {
                currentPage -= 1;
            }
            render();
        }

        function goPrevPage() {
            if (!canPrev()) return false;
            const step = mode === 'spread' ? 2 : 1;
            currentPage = Math.max(1, currentPage - step);
            if (mode === 'spread' && currentPage % 2 === 0 && currentPage > 1) {
                currentPage -= 1;
            }
            render();
            return true;
        }

        function goNextPage() {
            if (!canNext()) return false;
            const step = mode === 'spread' ? 2 : 1;
            currentPage = Math.min(numPages, currentPage + step);
            render();
            return true;
        }

        function setZoom(nextZoom) {
            zoom = Math.max(50, Math.min(240, nextZoom));
            render();
        }

        function zoomIn() { setZoom(zoom + 20); }
        function zoomOut() { setZoom(zoom - 20); }
        function zoomReset() { setZoom(100); }

        // Bind touch swipe & left/right click navigation on stageWrapEl
        let touchStartX = 0;
        let touchStartY = 0;
        function handleTouchStart(e) {
            if (mode === 'vertical' || zoom > 100 || !e.touches || e.touches.length !== 1) return;
            touchStartX = e.touches[0].clientX;
            touchStartY = e.touches[0].clientY;
        }
        function handleTouchEnd(e) {
            if (mode === 'vertical' || zoom > 100 || !e.changedTouches || e.changedTouches.length !== 1) return;
            const dx = e.changedTouches[0].clientX - touchStartX;
            const dy = e.changedTouches[0].clientY - touchStartY;
            if (Math.abs(dx) >= 45 && Math.abs(dx) > Math.abs(dy) * 1.2) {
                if (dx < 0) goNextPage();
                else goPrevPage();
            }
        }
        function handleStageClick(e) {
            if (mode === 'vertical' || zoom > 100 || fallbackActive) return;
            if (e.target.closest('button, a, select, input, iframe')) return;
            const rect = stageWrapEl.getBoundingClientRect();
            const relX = (e.clientX - rect.left) / rect.width;
            if (relX < 0.24) goPrevPage();
            else if (relX > 0.76) goNextPage();
        }

        if (stageWrapEl && handleInternalClicks) {
            stageWrapEl.addEventListener('touchstart', handleTouchStart, { passive: true });
            stageWrapEl.addEventListener('touchend', handleTouchEnd, { passive: true });
            stageWrapEl.addEventListener('click', handleStageClick);
        }

        let resizeTimer = null;
        function handleResize() {
            clearTimeout(resizeTimer);
            resizeTimer = setTimeout(() => {
                if (!destroyed && pdfDoc && !fallbackActive) render();
            }, 180);
        }
        window.addEventListener('resize', handleResize);

        async function load() {
            updateControls();
            if (!window.pdfjsLib || !window.pdfjsLib.getDocument) {
                renderIframeFallback('PDF.js를 불러오지 못해 브라우저 기본 PDF 뷰어로 표시합니다.');
                return;
            }
            try {
                if (statusEl) {
                    statusEl.textContent = 'PDF 악보를 불러오는 중입니다...';
                    statusEl.classList.remove('is-hidden', 'is-error');
                }
                const task = window.pdfjsLib.getDocument(pdfUrl);
                pdfDoc = await task.promise;
                if (destroyed) return;
                numPages = pdfDoc.numPages || 1;
                currentPage = 1;
                await render();
            } catch (err) {
                if (destroyed) return;
                renderIframeFallback('PDF를 커스텀 뷰어로 열지 못해 기본 뷰어로 전환했습니다.');
            }
        }

        function destroy() {
            destroyed = true;
            renderSeq += 1;
            clearTimeout(resizeTimer);
            window.removeEventListener('resize', handleResize);
            if (stageWrapEl) {
                stageWrapEl.removeEventListener('touchstart', handleTouchStart);
                stageWrapEl.removeEventListener('touchend', handleTouchEnd);
                stageWrapEl.removeEventListener('click', handleStageClick);
            }
            if (pdfDoc && typeof pdfDoc.destroy === 'function') {
                pdfDoc.destroy().catch(() => {});
            }
            pdfDoc = null;
        }

        load();

        return {
            setMode,
            setFitMode,
            goPrevPage,
            goNextPage,
            canPrev,
            canNext,
            zoomIn,
            zoomOut,
            zoomReset,
            rerender: render,
            getState,
            destroy,
        };
    }

    // Initialize inline PDF.js viewers on song_detail page
    const inlinePdfViewers = [];
    document.querySelectorAll('[data-pdf-viewer]').forEach((shell) => {
        const modeButtons = Array.from(shell.querySelectorAll('[data-pdf-mode]'));
        const prevButtons = Array.from(shell.querySelectorAll('[data-pdf-prev], [data-pdf-stage-prev]'));
        const nextButtons = Array.from(shell.querySelectorAll('[data-pdf-next], [data-pdf-stage-next]'));
        const zoomOutBtn = shell.querySelector('[data-pdf-zoom-out]');
        const zoomInBtn = shell.querySelector('[data-pdf-zoom-in]');
        const zoomResetBtn = shell.querySelector('[data-pdf-zoom-reset]');

        const viewer = createPdfViewer({
            pdfUrl: shell.dataset.pdfUrl,
            pdfTitle: shell.dataset.pdfTitle || 'PDF 악보',
            stageWrapEl: shell.querySelector('[data-pdf-stage-wrap]'),
            viewportEl: shell.querySelector('[data-pdf-viewport]'),
            statusEl: shell.querySelector('[data-pdf-status]'),
            pageInfoEl: shell.querySelector('[data-pdf-page-info]'),
            zoomDisplayEl: shell.querySelector('[data-pdf-zoom-display]'),
            modeButtons,
            prevButtons,
            nextButtons,
        });

        modeButtons.forEach((btn) => {
            btn.addEventListener('click', () => viewer.setMode(btn.dataset.pdfMode));
        });
        prevButtons.forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                viewer.goPrevPage();
            });
        });
        nextButtons.forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                viewer.goNextPage();
            });
        });
        if (zoomOutBtn) zoomOutBtn.addEventListener('click', () => viewer.zoomOut());
        if (zoomInBtn) zoomInBtn.addEventListener('click', () => viewer.zoomIn());
        if (zoomResetBtn) zoomResetBtn.addEventListener('click', () => viewer.zoomReset());

        inlinePdfViewers.push({ shell, viewer });
    });

    // Ensure inline PDF viewers re-measure width when switching sheet tabs
    if (sheetTabs.length && inlinePdfViewers.length) {
        sheetTabs.forEach((tab) => {
            tab.addEventListener('click', () => {
                setTimeout(() => {
                    inlinePdfViewers.forEach(({ shell, viewer }) => {
                        const card = shell.closest('[data-sheet-card]');
                        if (card && !card.classList.contains('hidden-tab')) {
                            viewer.rerender();
                        }
                    });
                }, 40);
            });
        });
    }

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

        // --- Performance Mode (Responsive Edge-to-Edge Fullscreen Focus Viewer) ---
        const perfModal = document.getElementById('performance-modal');
        const perfStage = document.getElementById('perf-stage');
        const perfSelect = document.getElementById('perf-sheet-select');
        const perfCounter = document.getElementById('perf-counter');
        const perfPrev = document.getElementById('perf-prev');
        const perfNext = document.getElementById('perf-next');
        const perfBottomPrev = document.getElementById('perf-bottom-prev');
        const perfBottomNext = document.getElementById('perf-bottom-next');
        const perfZoomGroup = document.getElementById('perf-zoom-group');
        const perfZoomDisplay = document.getElementById('perf-zoom-display');
        const perfFitModeButtons = Array.from(document.querySelectorAll('[data-perf-fit-mode]'));
        const perfSpreadBtn = document.getElementById('perf-spread-btn');
        const perfPdfPageInfo = document.getElementById('perf-pdf-page-info');
        const perfFullscreenBtn = document.getElementById('perf-fullscreen-btn');
        const perfOpenTab = document.getElementById('perf-open-tab');
        const perfToggleHud = document.getElementById('perf-toggle-hud');

        let perfIndex = 0;
        let perfZoom = 100;
        let perfFitMode = getSavedPerfFitMode();
        let activePerfPdfViewer = null;
        let perfResizeTimer = null;
        let perfFollowupTimer = null;

        function getActiveFullscreenEl() {
            return document.fullscreenElement || document.webkitFullscreenElement || null;
        }

        function syncFullscreenBtn() {
            if (!perfFullscreenBtn) return;
            perfFullscreenBtn.textContent = getActiveFullscreenEl() ? '전체화면 해제' : '전체화면';
        }

        function syncPerfHudBtn() {
            if (!perfToggleHud || !perfModal) return;
            perfToggleHud.textContent = perfModal.classList.contains('hud-hidden') ? '컨트롤 보이기' : '컨트롤 숨김';
        }

        function togglePerfHud() {
            if (!perfModal) return;
            perfModal.classList.toggle('hud-hidden');
            syncPerfHudBtn();
        }

        function getEffectivePerfFitMode(sheet) {
            if (sheet && !sheet.is_pdf && perfFitMode === 'spread') {
                return 'fit-page';
            }
            return perfFitMode;
        }

        function syncPerfFitClasses() {
            if (!perfModal) return;
            const sheet = allSheets[perfIndex];
            const effectiveMode = getEffectivePerfFitMode(sheet);
            const currentZoom = activePerfPdfViewer ? activePerfPdfViewer.getState().zoom : perfZoom;
            const allowScroll = effectiveMode === 'fit-width' || currentZoom > 100;

            perfModal.classList.toggle('perf-fit-page', effectiveMode === 'fit-page');
            perfModal.classList.toggle('perf-fit-width', effectiveMode === 'fit-width');
            perfModal.classList.toggle('perf-fit-spread', effectiveMode === 'spread');
            perfModal.classList.toggle('perf-scroll-y', allowScroll);

            perfFitModeButtons.forEach((btn) => {
                btn.classList.toggle('active', btn.dataset.perfFitMode === effectiveMode);
            });
            if (perfSpreadBtn) {
                perfSpreadBtn.style.display = sheet && sheet.is_pdf ? 'inline-flex' : 'none';
            }
        }

        function applyPerfImageStyle() {
            const img = perfStage ? perfStage.querySelector('img') : null;
            if (!img) return;
            if (perfFitMode === 'fit-width') {
                img.style.width = `${perfZoom}%`;
                img.style.height = 'auto';
                img.style.maxWidth = 'none';
                img.style.maxHeight = 'none';
                img.style.objectFit = '';
            } else if (perfZoom === 100) {
                img.style.width = '';
                img.style.height = '';
                img.style.maxWidth = '';
                img.style.maxHeight = '';
                img.style.objectFit = '';
            } else {
                img.style.width = `${perfZoom}%`;
                img.style.height = 'auto';
                img.style.maxWidth = 'none';
                img.style.maxHeight = 'none';
                img.style.objectFit = '';
            }
            if (perfZoomDisplay) perfZoomDisplay.textContent = `${perfZoom}%`;
            syncPerfFitClasses();
        }

        function destroyPerfPdfViewer() {
            if (activePerfPdfViewer) {
                activePerfPdfViewer.destroy();
                activePerfPdfViewer = null;
            }
        }

        function syncPerfNavButtons() {
            const pdfCanPrev = activePerfPdfViewer ? activePerfPdfViewer.canPrev() : false;
            const pdfCanNext = activePerfPdfViewer ? activePerfPdfViewer.canNext() : false;
            const disablePrev = !pdfCanPrev && perfIndex <= 0;
            const disableNext = !pdfCanNext && perfIndex >= allSheets.length - 1;
            if (perfPrev) perfPrev.disabled = disablePrev;
            if (perfNext) perfNext.disabled = disableNext;
            if (perfBottomPrev) perfBottomPrev.disabled = disablePrev;
            if (perfBottomNext) perfBottomNext.disabled = disableNext;
        }

        function renderPerfSheet() {
            if (!allSheets.length || !perfStage) return;
            destroyPerfPdfViewer();
            const sheet = allSheets[perfIndex];
            perfStage.innerHTML = '';
            perfStage.scrollTop = 0;
            perfStage.scrollLeft = 0;

            if (perfOpenTab) {
                perfOpenTab.href = sheet.url;
                perfOpenTab.style.display = sheet.url ? 'inline-flex' : 'none';
            }

            if (sheet.is_image) {
                const img = document.createElement('img');
                img.src = sheet.url;
                img.alt = sheet.label;
                perfStage.appendChild(img);
                if (perfZoomGroup) perfZoomGroup.style.display = 'inline-flex';
                if (perfPdfPageInfo) perfPdfPageInfo.style.display = 'none';
                applyPerfImageStyle();
            } else if (sheet.is_pdf) {
                if (perfZoomGroup) perfZoomGroup.style.display = 'inline-flex';
                if (perfPdfPageInfo) perfPdfPageInfo.style.display = 'inline-flex';

                const shell = document.createElement('div');
                shell.className = 'pdf-viewer-shell perf-pdf-shell';

                const stageWrap = document.createElement('div');
                stageWrap.className = 'pdf-stage-wrap';

                const statusEl = document.createElement('div');
                statusEl.className = 'pdf-status';
                statusEl.textContent = 'PDF 악보를 불러오는 중입니다...';

                const viewportEl = document.createElement('div');
                viewportEl.className = 'pdf-pages-viewport';

                stageWrap.append(statusEl, viewportEl);
                shell.appendChild(stageWrap);
                perfStage.appendChild(shell);

                activePerfPdfViewer = createPdfViewer({
                    pdfUrl: sheet.url,
                    pdfTitle: sheet.label,
                    stageWrapEl: stageWrap,
                    viewportEl,
                    statusEl,
                    pageInfoEl: perfPdfPageInfo,
                    zoomDisplayEl: perfZoomDisplay,
                    modeButtons: perfFitModeButtons,
                    initialZoom: perfZoom,
                    isPerformance: true,
                    fitMode: getEffectivePerfFitMode(sheet),
                    handleInternalClicks: false,
                    onStateChange: () => {
                        syncPerfFitClasses();
                        syncPerfNavButtons();
                    },
                });
            }

            syncPerfFitClasses();
            if (perfSelect) perfSelect.value = String(perfIndex);
            if (perfCounter) perfCounter.textContent = `${perfIndex + 1} / ${allSheets.length}`;
            syncPerfNavButtons();
        }

        function setPerfFitMode(nextFitMode) {
            if (!['fit-page', 'fit-width', 'spread'].includes(nextFitMode)) return;
            perfFitMode = nextFitMode;
            try {
                localStorage.setItem(PERF_FIT_MODE_KEY, perfFitMode);
            } catch (err) {}
            if (perfStage) {
                perfStage.scrollTop = 0;
                perfStage.scrollLeft = 0;
            }
            if (activePerfPdfViewer) {
                activePerfPdfViewer.setFitMode(nextFitMode);
            } else {
                applyPerfImageStyle();
            }
            syncPerfFitClasses();
            syncPerfNavButtons();
        }

        function schedulePerfReflow(withFollowup = false) {
            if (!perfModal || !perfModal.classList.contains('open')) return;
            clearTimeout(perfResizeTimer);
            clearTimeout(perfFollowupTimer);
            const run = () => {
                if (!perfModal.classList.contains('open')) return;
                syncFullscreenBtn();
                if (activePerfPdfViewer) activePerfPdfViewer.rerender();
                else applyPerfImageStyle();
            };
            perfResizeTimer = setTimeout(run, 100);
            if (withFollowup) {
                perfFollowupTimer = setTimeout(run, 280);
            }
        }

        function handlePerfPrev() {
            if (activePerfPdfViewer && activePerfPdfViewer.goPrevPage()) {
                if (perfStage) perfStage.scrollTop = 0;
                syncPerfNavButtons();
                return;
            }
            if (perfIndex > 0) {
                perfIndex -= 1;
                perfZoom = 100;
                renderPerfSheet();
            }
        }

        function handlePerfNext() {
            if (activePerfPdfViewer && activePerfPdfViewer.goNextPage()) {
                if (perfStage) perfStage.scrollTop = 0;
                syncPerfNavButtons();
                return;
            }
            if (perfIndex < allSheets.length - 1) {
                perfIndex += 1;
                perfZoom = 100;
                renderPerfSheet();
            }
        }

        function enterPerfFullscreen() {
            if (!perfModal) return;
            const req = perfModal.requestFullscreen || perfModal.webkitRequestFullscreen;
            if (req) {
                try {
                    const p = req.call(perfModal);
                    if (p && typeof p.catch === 'function') p.catch(() => {});
                } catch (err) {}
            }
        }

        function exitPerfFullscreen() {
            const exit = document.exitFullscreen || document.webkitExitFullscreen;
            if (getActiveFullscreenEl() && exit) {
                try {
                    const p = exit.call(document);
                    if (p && typeof p.catch === 'function') p.catch(() => {});
                } catch (err) {}
            }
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
            syncPerfHudBtn();
            document.body.style.overflow = 'hidden';
            renderPerfSheet();
            enterPerfFullscreen();
            schedulePerfReflow(true);
        }

        function closePerformanceMode() {
            if (!perfModal) return;
            clearTimeout(perfResizeTimer);
            clearTimeout(perfFollowupTimer);
            destroyPerfPdfViewer();
            exitPerfFullscreen();
            perfModal.classList.remove('open', 'hud-hidden', 'perf-scroll-y');
            document.body.style.overflow = '';
            syncFullscreenBtn();
        }

        document.querySelectorAll('[data-open-performance]').forEach((btn) => {
            btn.addEventListener('click', () => {
                const idx = Number(btn.dataset.openPerformance || 0);
                openPerformanceMode(idx);
            });
        });

        perfFitModeButtons.forEach((btn) => {
            btn.addEventListener('click', () => setPerfFitMode(btn.dataset.perfFitMode));
        });

        if (perfFullscreenBtn) {
            perfFullscreenBtn.addEventListener('click', () => {
                if (getActiveFullscreenEl()) exitPerfFullscreen();
                else enterPerfFullscreen();
            });
        }

        const perfClose = document.getElementById('perf-close');
        if (perfClose) perfClose.addEventListener('click', closePerformanceMode);
        if (perfPrev) perfPrev.addEventListener('click', handlePerfPrev);
        if (perfNext) perfNext.addEventListener('click', handlePerfNext);
        if (perfBottomPrev) perfBottomPrev.addEventListener('click', handlePerfPrev);
        if (perfBottomNext) perfBottomNext.addEventListener('click', handlePerfNext);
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
        if (perfZoomIn) {
            perfZoomIn.addEventListener('click', () => {
                if (activePerfPdfViewer) {
                    activePerfPdfViewer.zoomIn();
                } else {
                    perfZoom = Math.min(260, perfZoom + 20);
                    applyPerfImageStyle();
                }
            });
        }
        if (perfZoomOut) {
            perfZoomOut.addEventListener('click', () => {
                if (activePerfPdfViewer) {
                    activePerfPdfViewer.zoomOut();
                } else {
                    perfZoom = Math.max(40, perfZoom - 20);
                    applyPerfImageStyle();
                }
            });
        }
        if (perfZoomReset) {
            perfZoomReset.addEventListener('click', () => {
                if (activePerfPdfViewer) {
                    activePerfPdfViewer.zoomReset();
                } else {
                    perfZoom = 100;
                    applyPerfImageStyle();
                }
            });
        }

        if (perfToggleHud) {
            perfToggleHud.addEventListener('click', togglePerfHud);
        }

        // Unified tap-to-toggle HUD (center) & left/right navigation + swipe on #perf-stage
        if (perfStage) {
            let pTouchX = 0;
            let pTouchY = 0;
            let pTouchMoved = false;
            let lastTouchHandledAt = 0;

            perfStage.addEventListener('touchstart', (e) => {
                if (!e.touches || e.touches.length !== 1) return;
                pTouchX = e.touches[0].clientX;
                pTouchY = e.touches[0].clientY;
                pTouchMoved = false;
            }, { passive: true });

            perfStage.addEventListener('touchmove', (e) => {
                if (!e.touches || e.touches.length !== 1) return;
                const dx = e.touches[0].clientX - pTouchX;
                const dy = e.touches[0].clientY - pTouchY;
                if (Math.abs(dx) > 12 || Math.abs(dy) > 12) {
                    pTouchMoved = true;
                }
            }, { passive: true });

            perfStage.addEventListener('touchend', (e) => {
                if (!e.changedTouches || e.changedTouches.length !== 1) return;
                const dx = e.changedTouches[0].clientX - pTouchX;
                const dy = e.changedTouches[0].clientY - pTouchY;
                const currentZoom = activePerfPdfViewer ? activePerfPdfViewer.getState().zoom : perfZoom;

                if (currentZoom <= 100 && Math.abs(dx) >= 45 && Math.abs(dx) > Math.abs(dy) * 1.2) {
                    lastTouchHandledAt = Date.now();
                    if (dx < 0) handlePerfNext();
                    else handlePerfPrev();
                    return;
                }

                if (pTouchMoved) {
                    lastTouchHandledAt = Date.now();
                }
            }, { passive: true });

            perfStage.addEventListener('click', (e) => {
                if (Date.now() - lastTouchHandledAt < 350) return;
                if (e.target.closest('button, a, select, input, iframe')) return;
                const rect = perfStage.getBoundingClientRect();
                if (!rect.width) return;
                const relX = (e.clientX - rect.left) / rect.width;
                if (relX < 0.22) handlePerfPrev();
                else if (relX > 0.78) handlePerfNext();
                else togglePerfHud();
            });
        }

        // Responsive reflow on resize, tablet rotation, fullscreen & visualViewport changes
        window.addEventListener('resize', () => schedulePerfReflow(false));
        window.addEventListener('orientationchange', () => schedulePerfReflow(true));
        document.addEventListener('fullscreenchange', () => schedulePerfReflow(true));
        document.addEventListener('webkitfullscreenchange', () => schedulePerfReflow(true));
        if (window.visualViewport) {
            window.visualViewport.addEventListener('resize', () => schedulePerfReflow(false));
        }

        // Keyboard shortcuts for Lightbox, Performance Mode & visible inline PDF viewer
        document.addEventListener('keydown', (e) => {
            const tag = (e.target && e.target.tagName) ? e.target.tagName.toLowerCase() : '';
            if (['input', 'textarea', 'select'].includes(tag) || (e.target && e.target.isContentEditable)) {
                return;
            }

            if (lightbox && lightbox.classList.contains('open')) {
                if (e.key === 'Escape') closeLightbox();
                else if (e.key === 'ArrowLeft' && lbIndex > 0) { lbIndex--; lbZoom = 100; renderLightbox(); }
                else if (e.key === 'ArrowRight' && lbIndex < imageSheets.length - 1) { lbIndex++; lbZoom = 100; renderLightbox(); }
                else if (e.key === '+' || e.key === '=') { lbZoom = Math.min(260, lbZoom + 20); renderLightbox(); }
                else if (e.key === '-') { lbZoom = Math.max(40, lbZoom - 20); renderLightbox(); }
                else if (e.key === '0') { lbZoom = 100; renderLightbox(); }
            } else if (perfModal && perfModal.classList.contains('open')) {
                if (e.key === 'Escape') closePerformanceMode();
                else if (e.key === 'ArrowLeft') { e.preventDefault(); handlePerfPrev(); }
                else if (e.key === 'ArrowRight') { e.preventDefault(); handlePerfNext(); }
                else if (e.key === '+' || e.key === '=') {
                    if (activePerfPdfViewer) activePerfPdfViewer.zoomIn();
                    else { perfZoom = Math.min(260, perfZoom + 20); renderPerfSheet(); }
                } else if (e.key === '-') {
                    if (activePerfPdfViewer) activePerfPdfViewer.zoomOut();
                    else { perfZoom = Math.max(40, perfZoom - 20); renderPerfSheet(); }
                } else if (e.key === '0') {
                    if (activePerfPdfViewer) activePerfPdfViewer.zoomReset();
                    else { perfZoom = 100; renderPerfSheet(); }
                }
            } else if (inlinePdfViewers.length && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
                const activeInline = inlinePdfViewers.find(({ shell }) => {
                    const card = shell.closest('[data-sheet-card]');
                    return card && !card.classList.contains('hidden-tab');
                });
                if (activeInline) {
                    const state = activeInline.viewer.getState();
                    if (state.mode !== 'vertical') {
                        if (e.key === 'ArrowLeft') activeInline.viewer.goPrevPage();
                        else activeInline.viewer.goNextPage();
                    }
                }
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
       9. Gemini AI Sheet Scanner (Single & Bulk — Admin Only)
       ---------------------------------------------------------------------- */
    const AI_SCANNED_DONE_HTML =
        '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
        '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/>' +
        '<polyline points="22 4 12 14.01 9 11.01"/>' +
        '</svg> AI 스캔 완료';

    const aiScanBtn = document.getElementById('ai-scan-sheet-btn');
    if (aiScanBtn && aiScanBtn.dataset.scanUrl) {
        const originalHtml = aiScanBtn.innerHTML;
        aiScanBtn.addEventListener('click', async () => {
            if (aiScanBtn.disabled) return;
            const url = aiScanBtn.dataset.scanUrl;
            aiScanBtn.disabled = true;
            aiScanBtn.innerHTML = '<span class="btn-spinner" aria-hidden="true"></span> 스캔 중...';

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
                    if (data.is_ai_scanned) {
                        aiScanBtn.className = 'btn btn-emerald';
                        aiScanBtn.innerHTML = AI_SCANNED_DONE_HTML;
                        aiScanBtn.disabled = true;
                        showToast(data.error || '이미 AI 스캔이 완료된 곡입니다.', 'amber');
                        return;
                    }
                    throw new Error(data.error || 'AI 스캔 중 오류가 발생했습니다.');
                }

                const keyEl = document.getElementById('detail-song-key');
                const bpmEl = document.getElementById('detail-song-bpm');
                if (keyEl && data.key) {
                    keyEl.textContent = data.key;
                }
                if (bpmEl && data.bpm) {
                    bpmEl.textContent = `${data.bpm} BPM`;
                }

                aiScanBtn.className = 'btn btn-emerald';
                aiScanBtn.innerHTML = AI_SCANNED_DONE_HTML;
                aiScanBtn.disabled = true;
                aiScanBtn.title = '이미 AI 스캔이 완료된 곡입니다';

                const parts = [];
                if (data.bpm) parts.push(`${data.bpm} BPM`);
                if (data.key) parts.push(`${data.key} Key`);
                const summary = parts.length ? parts.join(' / ') : '추출된 BPM·키 없음';
                showToast(`스캔 완료: ${summary}`);
            } catch (err) {
                aiScanBtn.disabled = false;
                aiScanBtn.innerHTML = originalHtml;
                showToast(err.message || 'AI 스캔에 실패했습니다.', 'error');
            }
        });
    }

    const bulkAiScanBtn = document.getElementById('bulk-ai-scan-btn');
    if (bulkAiScanBtn && songsContainer) {
        const originalBulkHtml = bulkAiScanBtn.innerHTML;
        bulkAiScanBtn.addEventListener('click', async () => {
            const checked = Array.from(songsContainer.querySelectorAll('.song-select-cb:checked'));
            if (!checked.length) {
                showToast('먼저 스캔할 곡을 선택해 주세요.', 'amber');
                return;
            }

            const songIds = checked.map((cb) => Number(cb.value));
            const url = bulkAiScanBtn.dataset.bulkScanUrl;
            bulkAiScanBtn.disabled = true;
            bulkAiScanBtn.innerHTML = '<span class="btn-spinner" aria-hidden="true"></span> 스캔 중...';

            try {
                const resp = await fetch(url, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': getCsrfToken(),
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                    body: JSON.stringify({ song_ids: songIds }),
                });
                const data = await resp.json();
                if (!resp.ok || !data.ok) {
                    throw new Error(data.error || '일괄 AI 스캔 중 오류가 발생했습니다.');
                }

                (data.updated_songs || []).forEach((item) => {
                    const row = songsContainer.querySelector(`.song-item[data-song-id="${item.id}"]`);
                    if (!row) return;
                    row.dataset.aiScanned = '1';

                    const extraMeta = row.querySelector('[data-song-extra-meta]');
                    if (extraMeta) {
                        extraMeta.innerHTML = '';
                        if (item.key) {
                            const keyBadge = document.createElement('span');
                            keyBadge.className = 'badge badge-meta';
                            keyBadge.textContent = item.key;
                            extraMeta.appendChild(keyBadge);
                        }
                        if (item.bpm) {
                            const bpmBadge = document.createElement('span');
                            bpmBadge.className = 'badge badge-meta';
                            bpmBadge.textContent = `${item.bpm} BPM`;
                            extraMeta.appendChild(bpmBadge);
                        }
                    }
                });

                checked.forEach((cb) => {
                    cb.checked = false;
                });
                if (typeof window.__syncBulkUI === 'function') {
                    window.__syncBulkUI();
                }

                showToast(
                    data.message || `${data.scanned_count}곡 스캔 완료`,
                    data.scanned_count > 0 ? 'success' : 'amber'
                );
            } catch (err) {
                showToast(err.message || '일괄 AI 스캔 실패', 'error');
            } finally {
                bulkAiScanBtn.disabled = false;
                bulkAiScanBtn.innerHTML = originalBulkHtml;
            }
        });
    }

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

    /* ----------------------------------------------------------------------
       9. Dark / Light Theme Toggle (persisted in localStorage 'pb_theme')
       ---------------------------------------------------------------------- */
    const themeToggleBtn = document.getElementById('theme-toggle-btn');
    function syncThemeButton() {
        if (!themeToggleBtn) return;
        const current = document.documentElement.getAttribute('data-theme') || 'light';
        const isDark = current === 'dark';
        themeToggleBtn.textContent = isDark ? 'LIGHT MODE' : 'DARK MODE';
        themeToggleBtn.title = isDark ? '라이트 모드로 전환' : '다크 모드로 전환';
        themeToggleBtn.setAttribute('aria-pressed', isDark ? 'true' : 'false');
    }
    if (themeToggleBtn) {
        syncThemeButton();
        themeToggleBtn.addEventListener('click', () => {
            const current = document.documentElement.getAttribute('data-theme') || 'light';
            const next = current === 'dark' ? 'light' : 'dark';
            document.documentElement.setAttribute('data-theme', next);
            try {
                localStorage.setItem('pb_theme', next);
            } catch (e) {}
            syncThemeButton();
        });
    }

    /* Mobile / Tablet Sidebar Drawer (< 1024px) */
    const appSidebar = document.getElementById('app-sidebar');
    const mobileSidebarToggle = document.getElementById('mobile-sidebar-toggle');
    const mobileSidebarClose = document.getElementById('mobile-sidebar-close');
    const sidebarBackdrop = document.getElementById('sidebar-backdrop');
    if (appSidebar && mobileSidebarToggle) {
        function setSidebarOpen(open) {
            appSidebar.classList.toggle('is-open', open);
            if (sidebarBackdrop) sidebarBackdrop.classList.toggle('open', open);
            mobileSidebarToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
        }
        mobileSidebarToggle.addEventListener('click', () => {
            setSidebarOpen(!appSidebar.classList.contains('is-open'));
        });
        if (mobileSidebarClose) {
            mobileSidebarClose.addEventListener('click', () => setSidebarOpen(false));
        }
        if (sidebarBackdrop) {
            sidebarBackdrop.addEventListener('click', () => setSidebarOpen(false));
        }
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && appSidebar.classList.contains('is-open')) {
                setSidebarOpen(false);
            }
        });
    }

    /* ----------------------------------------------------------------------
       10. Superuser-Only Site Name Editor Modal
       ---------------------------------------------------------------------- */
    const openSiteNameBtn = document.getElementById('open-site-name-modal');
    const siteNameModal = document.getElementById('site-name-modal');
    const cancelSiteNameBtn = document.getElementById('cancel-site-name-modal');
    const siteNameForm = document.getElementById('site-name-form');
    const siteNameInput = document.getElementById('site-name-input');
    const saveSiteNameBtn = document.getElementById('save-site-name-btn');
    const brandTitleEl = document.getElementById('site-brand-title');
    const footerNameEl = document.getElementById('site-footer-name');

    if (openSiteNameBtn && siteNameModal && siteNameForm && siteNameInput) {
        openSiteNameBtn.addEventListener('click', () => {
            if (brandTitleEl) {
                siteNameInput.value = brandTitleEl.textContent.trim();
            }
            siteNameModal.classList.add('open');
            setTimeout(() => siteNameInput.focus(), 40);
        });
        if (cancelSiteNameBtn) {
            cancelSiteNameBtn.addEventListener('click', () => siteNameModal.classList.remove('open'));
        }
        siteNameModal.addEventListener('click', (e) => {
            if (e.target === siteNameModal) siteNameModal.classList.remove('open');
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && siteNameModal.classList.contains('open')) {
                siteNameModal.classList.remove('open');
            }
        });

        siteNameForm.addEventListener('submit', async (e) => {
            e.preventDefault();
            const newName = siteNameInput.value.trim();
            if (!newName) {
                showToast('사이트 이름을 입력해 주세요.', 'error');
                return;
            }
            if (saveSiteNameBtn) saveSiteNameBtn.disabled = true;
            try {
                const resp = await fetch(siteNameForm.dataset.saveUrl, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': getCsrfToken(),
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                    body: JSON.stringify({ site_name: newName }),
                });
                const data = await resp.json();
                if (!resp.ok || !data.ok) {
                    throw new Error(data.error || '사이트 이름 변경에 실패했습니다.');
                }
                const oldName = brandTitleEl ? brandTitleEl.textContent.trim() : '';
                if (brandTitleEl) brandTitleEl.textContent = data.site_name;
                if (footerNameEl) footerNameEl.textContent = data.site_name;
                if (oldName && document.title.includes(oldName)) {
                    document.title = document.title.replaceAll(oldName, data.site_name);
                } else if (!document.title) {
                    document.title = data.site_name;
                }
                siteNameModal.classList.remove('open');
                showToast(data.message || '사이트 이름이 변경되었습니다.');
            } catch (err) {
                showToast(err.message || '사이트 이름 변경 실패', 'error');
            } finally {
                if (saveSiteNameBtn) saveSiteNameBtn.disabled = false;
            }
        });
    }

    /* ----------------------------------------------------------------------
       11. Public Live Song Request Modal (Anonymous & Logged-in Visitors)
       ---------------------------------------------------------------------- */
    const pubReqModal = document.getElementById('public-request-modal');
    const pubReqForm = document.getElementById('public-request-form');
    const pubReqSongLabel = document.getElementById('pub-req-song-label');
    const pubReqSongId = document.getElementById('pub-req-song-id');
    const pubReqRequester = document.getElementById('pub-req-requester');
    const pubReqMessage = document.getElementById('pub-req-message');
    const pubReqCancel = document.getElementById('cancel-public-request');
    const pubReqSubmit = document.getElementById('submit-public-request');
    const REQUESTER_NICK_KEY = 'pb_requester_nick';

    function openPublicRequest(id, label, keepMessage = false) {
        if (pubReqSongId) pubReqSongId.value = id;
        if (pubReqSongLabel) pubReqSongLabel.textContent = label;
        if (pubReqRequester && !pubReqRequester.value) {
            try {
                pubReqRequester.value = localStorage.getItem(REQUESTER_NICK_KEY) || '';
            } catch (err) {}
        }
        if (pubReqMessage && !keepMessage) pubReqMessage.value = '';
        pubReqModal.classList.add('open');
        const target = pubReqRequester?.value && pubReqMessage ? pubReqMessage : pubReqRequester;
        setTimeout(() => target?.focus(), 40);
    }

    document.addEventListener('click', async (event) => {
        const btn = event.target.closest('[data-random-song-btn]');
        if (!btn) return;
        event.preventDefault();
        if (btn.disabled) return;
        const inModal = btn.dataset.randomSongBtn === 'modal' || !!btn.closest('#public-request-modal');
        const params = window.__getPlaylistFilterParams?.() || new URLSearchParams();
        if (inModal && pubReqSongId?.value) params.set('exclude_id', pubReqSongId.value);
        btn.disabled = true;
        try {
            const url = btn.dataset.randomUrl || '/api/songs/random/';
            const response = await fetch(`${url}?${params}`);
            const data = await response.json();
            if (!response.ok || !data.ok) {
                showToast(data.error || '추천곡을 불러오지 못했습니다.', 'amber');
                return;
            }
            const { id, number, title, artist } = data.song;
            const prefix = number == null ? '' : `#${String(number).padStart(3, '0')} `;
            const label = prefix + title + (artist ? ` — ${artist}` : '');
            if (pubReqModal) {
                openPublicRequest(id, label, inModal);
                if (data.already_played_today) showToast('오늘 이미 연주 완료된 곡입니다.', 'amber');
            } else {
                showToast(`추천곡: ${label}`);
            }
        } catch (err) {
            showToast('추천곡을 불러오지 못했습니다.', 'error');
        } finally {
            btn.disabled = false;
        }
    });

    if (pubReqModal && pubReqForm && pubReqRequester) {
        function closePubReqModal() {
            pubReqModal.classList.remove('open');
        }

        document.addEventListener('click', (e) => {
            const btn = e.target.closest('[data-open-song-request]');
            if (!btn) return;
            e.preventDefault();
            e.stopPropagation();

            const songId = btn.dataset.songId || '';
            const songTitle = btn.dataset.songTitle || '';
            const songArtist = btn.dataset.songArtist || '';
            openPublicRequest(songId, songArtist ? `${songTitle} — ${songArtist}` : songTitle);
        });

        if (pubReqCancel) pubReqCancel.addEventListener('click', closePubReqModal);
        pubReqModal.addEventListener('click', (e) => {
            if (e.target === pubReqModal) closePubReqModal();
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && pubReqModal.classList.contains('open')) {
                closePubReqModal();
            }
        });

        pubReqForm.addEventListener('submit', async (e) => {
            e.preventDefault();
            const requester = pubReqRequester.value.trim();
            const message = pubReqMessage ? pubReqMessage.value.trim() : '';
            const songId = pubReqSongId ? pubReqSongId.value.trim() : '';
            if (!requester) {
                showToast('시청자 닉네임을 입력해 주세요.', 'error');
                return;
            }
            if (pubReqSubmit) pubReqSubmit.disabled = true;
            try {
                const resp = await fetch(pubReqForm.dataset.requestUrl, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': getCsrfToken(),
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                    body: JSON.stringify({
                        song_id: songId || null,
                        requester,
                        message,
                    }),
                });
                const data = await resp.json();
                if (!resp.ok || !data.ok) {
                    showToast(data.error || '곡 신청에 실패했습니다.', 'error');
                    return;
                }
                try {
                    localStorage.setItem(REQUESTER_NICK_KEY, requester);
                } catch (err) {}
                closePubReqModal();
                showToast(
                    data.message || '신청이 완료되었습니다!',
                    data.auto_approved ? 'success' : 'amber'
                );
            } catch (err) {
                showToast('네트워크 오류가 발생했습니다.', 'error');
            } finally {
                if (pubReqSubmit) pubReqSubmit.disabled = false;
            }
        });
    }
})();
