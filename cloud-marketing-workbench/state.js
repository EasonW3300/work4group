(function exposeState(root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.CloudMarketingState = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function createStateApi() {
  const STORAGE_KEY = 'cloud-marketing-workbench-state-v1';
  const PLATFORM_IDS = ['xiaohongshu', 'wechat', 'bilibili', 'zhihu'];
  const CHANNEL_IDS = ['xiaohongshu', 'general'];

  function createDefaultState() {
    return {
      generated: {},
      latestProductId: null,
      platformAuth: { xiaohongshu: false, wechat: false, bilibili: false, zhihu: false },
      selectedPlatforms: [],
      lastVisitedSource: 'baizhi',
      recoveredFromInvalid: false
    };
  }

  function normalizeChannel(value, fallback) {
    const source = value && typeof value === 'object' ? value : {};
    const base = fallback && typeof fallback === 'object' ? fallback : {};
    return {
      title: typeof source.title === 'string' ? Array.from(source.title).slice(0, 20).join('') : (base.title || ''),
      copy: typeof source.copy === 'string' ? source.copy : (base.copy || ''),
      imageVersion: Number.isInteger(source.imageVersion) && source.imageVersion > 0 ? source.imageVersion : (base.imageVersion || 1),
      ...(Number.isInteger(source.imageCount) ? { imageCount: Math.min(3, Math.max(1, source.imageCount)) } : (Number.isInteger(base.imageCount) ? { imageCount: base.imageCount } : {}))
    };
  }

  function normalizeState(value) {
    const defaults = createDefaultState();
    if (!value || typeof value !== 'object' || Array.isArray(value)) return defaults;
    const generated = {};
    if (value.generated && typeof value.generated === 'object' && !Array.isArray(value.generated)) {
      Object.entries(value.generated).forEach(([productId, record]) => {
        if (!record || typeof record !== 'object' || !record.xiaohongshu || !record.general) return;
        generated[productId] = {
          generatedAt: typeof record.generatedAt === 'string' ? record.generatedAt : null,
          savedAt: typeof record.savedAt === 'string' ? record.savedAt : null,
          imageVersion: Number.isInteger(record.imageVersion) && record.imageVersion > 0 ? record.imageVersion : 1,
          xiaohongshu: normalizeChannel(record.xiaohongshu),
          general: normalizeChannel(record.general, { imageCount: 3 })
        };
      });
    }
    const platformAuth = { ...defaults.platformAuth };
    PLATFORM_IDS.forEach((id) => {
      if (typeof value.platformAuth?.[id] === 'boolean') platformAuth[id] = value.platformAuth[id];
    });
    const selectedPlatforms = Array.isArray(value.selectedPlatforms)
      ? [...new Set(value.selectedPlatforms.filter((id) => typeof id === 'string' && PLATFORM_IDS.includes(id) && platformAuth[id]))]
      : [];
    return {
      generated,
      latestProductId: typeof value.latestProductId === 'string' ? value.latestProductId : null,
      platformAuth,
      selectedPlatforms,
      lastVisitedSource: value.lastVisitedSource === 'baichuan' ? 'baichuan' : 'baizhi',
      recoveredFromInvalid: value.recoveredFromInvalid === true
    };
  }

  function loadState(storage) {
    try {
      const raw = storage?.getItem(STORAGE_KEY);
      if (!raw) return createDefaultState();
      return normalizeState(JSON.parse(raw));
    } catch (_error) {
      storage?.removeItem(STORAGE_KEY);
      return { ...createDefaultState(), recoveredFromInvalid: true };
    }
  }

  function saveState(storage, state) {
    const normalized = normalizeState(state);
    storage?.setItem(STORAGE_KEY, JSON.stringify(normalized));
    return normalized;
  }

  function initializeState(storage, initialState) {
    try {
      const raw = storage?.getItem(STORAGE_KEY);
      if (raw === null || typeof raw === 'undefined') {
        return saveState(storage, initialState || createDefaultState());
      }
      const loaded = loadState(storage);
      if (loaded.recoveredFromInvalid) {
        saveState(storage, { ...loaded, recoveredFromInvalid: false });
      }
      return loaded;
    } catch (_error) {
      return loadState(storage);
    }
  }

  function generateForProduct(state, productId, content, now) {
    const current = state.generated[productId];
    const imageVersion = current ? current.imageVersion + 1 : 1;
    return {
      ...state,
      latestProductId: productId,
      generated: {
        ...state.generated,
        [productId]: {
          generatedAt: current ? current.generatedAt : now,
          savedAt: current ? current.savedAt : null,
          imageVersion,
          xiaohongshu: { ...content.xiaohongshu, imageVersion },
          general: { ...content.general, imageVersion }
        }
      }
    };
  }

  function saveChannelDraft(state, productId, channel, draft, now) {
    if (!CHANNEL_IDS.includes(channel) || !state.generated[productId]) return state;
    const record = state.generated[productId];
    const current = record[channel];
    const nextChannel = {
      ...current,
      title: Array.from(typeof draft?.title === 'string' ? draft.title : current.title).slice(0, 20).join(''),
      copy: typeof draft?.copy === 'string' ? draft.copy : current.copy
    };
    return {
      ...state,
      generated: {
        ...state.generated,
        [productId]: { ...record, savedAt: now, [channel]: nextChannel }
      }
    };
  }

  function regenerateChannel(state, productId, channel, content, now) {
    if (!CHANNEL_IDS.includes(channel) || !state.generated[productId] || !content?.[channel]) return state;
    const record = state.generated[productId];
    const imageVersion = record.imageVersion + 1;
    return {
      ...state,
      generated: {
        ...state.generated,
        [productId]: {
          ...record,
          savedAt: now,
          imageVersion,
          [channel]: { ...content[channel], imageVersion }
        }
      }
    };
  }

  function regenerateImages(state, productId, channel, now) {
    if (!CHANNEL_IDS.includes(channel) || !state.generated[productId]) return state;
    const record = state.generated[productId];
    const current = record[channel];
    return {
      ...state,
      generated: {
        ...state.generated,
        [productId]: {
          ...record,
          savedAt: now,
          imageVersion: Math.max(record.imageVersion, current.imageVersion + 1),
          [channel]: { ...current, imageVersion: current.imageVersion + 1 }
        }
      }
    };
  }

  function setPlatformAuthenticated(state, platformId, authenticated) {
    if (!PLATFORM_IDS.includes(platformId)) return state;
    const selectedPlatforms = authenticated
      ? state.selectedPlatforms
      : state.selectedPlatforms.filter((id) => id !== platformId);
    return {
      ...state,
      platformAuth: { ...state.platformAuth, [platformId]: Boolean(authenticated) },
      selectedPlatforms
    };
  }

  function togglePlatformSelection(state, platformId) {
    if (!state.platformAuth[platformId]) return state;
    const selected = state.selectedPlatforms.includes(platformId);
    return {
      ...state,
      selectedPlatforms: selected
        ? state.selectedPlatforms.filter((id) => id !== platformId)
        : [...state.selectedPlatforms, platformId]
    };
  }

  function resolvePublishProduct(state, requestedProductId) {
    if (requestedProductId && state.generated[requestedProductId]) return requestedProductId;
    if (state.latestProductId && state.generated[state.latestProductId]) return state.latestProductId;
    return null;
  }

  return {
    STORAGE_KEY,
    createDefaultState,
    normalizeState,
    loadState,
    saveState,
    initializeState,
    generateForProduct,
    saveChannelDraft,
    regenerateChannel,
    regenerateImages,
    setPlatformAuthenticated,
    togglePlatformSelection,
    resolvePublishProduct
  };
});
