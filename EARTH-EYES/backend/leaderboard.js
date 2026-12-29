/**
 * Planting Leaderboard Store (backend/leaderboard.js)
 * =================================================
 * Zero-dependency JSON store for NGO and Individual tree-planting entries.
 * Aggregates multiple planting drives per participant (case-insensitive within
 * category), ranks by total trees planted, and persists atomically to disk.
 */
'use strict';

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const DATA_FILE = path.join(__dirname, 'data', 'leaderboard.json');
const MAX_RECORDS = 5000;
const MAX_TREES = 10_000_000;

const DEFAULT_SEED = [
  // NGOs
  {
    id: 'seed-ngo-1',
    category: 'ngo',
    name: 'SankalpTaru Foundation',
    trees: 148500,
    location: 'Dehradun, Uttarakhand',
    lat: 30.3165,
    lon: 78.0322,
    createdAt: '2026-11-18T09:15:00.000Z',
  },
  {
    id: 'seed-ngo-2',
    category: 'ngo',
    name: 'SayTrees Environmental Trust',
    trees: 112400,
    location: 'Bengaluru, Karnataka',
    lat: 12.9716,
    lon: 77.5946,
    createdAt: '2026-11-21T11:30:00.000Z',
  },
  {
    id: 'seed-ngo-3',
    category: 'ngo',
    name: 'Instituto Socioambiental',
    trees: 94200,
    location: 'Santarém, Pará, Brazil',
    lat: -2.4431,
    lon: -54.7083,
    createdAt: '2026-11-12T14:20:00.000Z',
  },
  {
    id: 'seed-ngo-4',
    category: 'ngo',
    name: 'Green Belt Movement',
    trees: 81600,
    location: 'Nyeri, Rift Valley, Kenya',
    lat: -0.4201,
    lon: 36.9476,
    createdAt: '2026-11-25T08:40:00.000Z',
  },
  {
    id: 'seed-ngo-5',
    category: 'ngo',
    name: 'Grow-Trees Community',
    trees: 67350,
    location: 'Udaipur, Rajasthan',
    lat: 24.5854,
    lon: 73.7125,
    createdAt: '2026-11-08T10:05:00.000Z',
  },
  {
    id: 'seed-ngo-6',
    category: 'ngo',
    name: 'Borneo Nature Foundation',
    trees: 53900,
    location: 'Palangka Raya, Kalimantan',
    lat: -2.2136,
    lon: 113.9108,
    createdAt: '2026-11-28T06:50:00.000Z',
  },
  {
    id: 'seed-ngo-7',
    category: 'ngo',
    name: 'Sundarbans Mangrove Collective',
    trees: 41800,
    location: 'Gosaba, West Bengal',
    lat: 22.1642,
    lon: 88.8065,
    createdAt: '2026-12-01T07:25:00.000Z',
  },
  {
    id: 'seed-ngo-8',
    category: 'ngo',
    name: 'Aravalli Rewilding Network',
    trees: 29450,
    location: 'Gurugram, Haryana',
    lat: 28.4595,
    lon: 77.0266,
    createdAt: '2026-12-04T12:10:00.000Z',
  },

  // Individuals
  {
    id: 'seed-ind-1',
    category: 'individual',
    name: 'Raghavendra Kulkarni',
    trees: 4250,
    location: 'Coorg, Karnataka',
    lat: 12.3375,
    lon: 75.8069,
    createdAt: '2026-11-19T10:00:00.000Z',
  },
  {
    id: 'seed-ind-2',
    category: 'individual',
    name: 'Meera Deshmukh',
    trees: 3180,
    location: 'Satara, Maharashtra',
    lat: 17.6805,
    lon: 74.0183,
    createdAt: '2026-11-23T15:15:00.000Z',
  },
  {
    id: 'seed-ind-3',
    category: 'individual',
    name: 'Lucas Ferreira',
    trees: 2640,
    location: 'Manaus, Amazonas, Brazil',
    lat: -3.119,
    lon: -60.0217,
    createdAt: '2026-11-15T16:45:00.000Z',
  },
  {
    id: 'seed-ind-4',
    category: 'individual',
    name: 'Ananya Negi',
    trees: 1950,
    location: 'Rishikesh, Uttarakhand',
    lat: 30.0869,
    lon: 78.2676,
    createdAt: '2026-11-29T08:30:00.000Z',
  },
  {
    id: 'seed-ind-5',
    category: 'individual',
    name: 'Wanjiku Kamau',
    trees: 1420,
    location: 'Nanyuki, Laikipia, Kenya',
    lat: 0.0167,
    lon: 37.0728,
    createdAt: '2026-12-02T09:20:00.000Z',
  },
  {
    id: 'seed-ind-6',
    category: 'individual',
    name: 'Devendra Singh',
    trees: 980,
    location: 'Jodhpur, Rajasthan',
    lat: 26.2389,
    lon: 73.0243,
    createdAt: '2026-12-05T11:00:00.000Z',
  },
  {
    id: 'seed-ind-7',
    category: 'individual',
    name: 'Priya Nair',
    trees: 640,
    location: 'Wayanad, Kerala',
    lat: 11.6854,
    lon: 76.132,
    createdAt: '2026-12-07T07:45:00.000Z',
  },
  {
    id: 'seed-ind-8',
    category: 'individual',
    name: 'Harshvardhan Joshi',
    trees: 390,
    location: 'Nainital, Uttarakhand',
    lat: 29.3919,
    lon: 79.4542,
    createdAt: '2026-12-09T13:15:00.000Z',
  },
];

function cleanText(value) {
  return String(value ?? '')
    .replace(/[\u0000-\u001f\u007f]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function normalizeKey(category, name) {
  return `${category}::${cleanText(name).toLowerCase()}`;
}

function badRequest(message) {
  return Object.assign(new Error(message), { status: 400 });
}

function parseTrees(value) {
  if (typeof value === 'number') {
    if (!Number.isInteger(value) || value < 1 || value > MAX_TREES) {
      throw badRequest(`Trees planted must be a whole number between 1 and ${MAX_TREES.toLocaleString('en-US')}.`);
    }
    return value;
  }
  if (typeof value === 'string') {
    const trimmed = value.trim();
    if (!/^\d+$/.test(trimmed)) {
      throw badRequest(`Trees planted must be a whole number between 1 and ${MAX_TREES.toLocaleString('en-US')}.`);
    }
    const n = Number(trimmed);
    if (!Number.isSafeInteger(n) || n < 1 || n > MAX_TREES) {
      throw badRequest(`Trees planted must be a whole number between 1 and ${MAX_TREES.toLocaleString('en-US')}.`);
    }
    return n;
  }
  throw badRequest('Trees planted must be a valid whole number.');
}

function parseCoords(rawLat, rawLon) {
  const hasLat = rawLat !== undefined && rawLat !== null && rawLat !== '';
  const hasLon = rawLon !== undefined && rawLon !== null && rawLon !== '';
  if (!hasLat && !hasLon) return { lat: null, lon: null };
  if (hasLat !== hasLon) {
    throw badRequest('Both latitude and longitude are required when coordinates are provided.');
  }
  const lat = typeof rawLat === 'number' ? rawLat : Number(String(rawLat).trim());
  const lon = typeof rawLon === 'number' ? rawLon : Number(String(rawLon).trim());
  if (!Number.isFinite(lat) || !Number.isFinite(lon) || lat < -85 || lat > 85 || lon < -180 || lon > 180) {
    throw badRequest('Coordinates must be finite numbers with latitude in [-85, 85] and longitude in [-180, 180].');
  }
  return {
    lat: Number(lat.toFixed(5)),
    lon: Number(lon.toFixed(5)),
  };
}

function compareByTimeAsc(a, b) {
  const ta = Date.parse(a.createdAt || '') || 0;
  const tb = Date.parse(b.createdAt || '') || 0;
  return ta - tb;
}

function aggregate(records) {
  const groups = new Map();
  let updatedAt = null;

  const sorted = [...records].sort(compareByTimeAsc);
  for (const r of sorted) {
    if (!r || (r.category !== 'ngo' && r.category !== 'individual')) continue;
    const key = normalizeKey(r.category, r.name);
    if (!updatedAt || (Date.parse(r.createdAt || '') || 0) > (Date.parse(updatedAt) || 0)) {
      updatedAt = r.createdAt || updatedAt;
    }
    let item = groups.get(key);
    if (!item) {
      item = {
        key,
        category: r.category,
        name: cleanText(r.name),
        trees: 0,
        drives: 0,
        location: cleanText(r.location),
        locations: [],
        lat: null,
        lon: null,
        lastPlantedAt: r.createdAt || null,
      };
      groups.set(key, item);
    }

    item.name = cleanText(r.name) || item.name;
    item.trees += Number(r.trees) || 0;
    item.drives += 1;

    const loc = cleanText(r.location);
    if (loc) {
      item.location = loc;
      const locLower = loc.toLowerCase();
      item.locations = [loc, ...item.locations.filter(x => x.toLowerCase() !== locLower)];
    }

    if (Number.isFinite(r.lat) && Number.isFinite(r.lon)) {
      item.lat = r.lat;
      item.lon = r.lon;
    }

    if (r.createdAt && (!item.lastPlantedAt || Date.parse(r.createdAt) >= Date.parse(item.lastPlantedAt))) {
      item.lastPlantedAt = r.createdAt;
    }
  }

  const sortParticipants = (a, b) => {
    if (b.trees !== a.trees) return b.trees - a.trees;
    const ta = Date.parse(a.lastPlantedAt || '') || 0;
    const tb = Date.parse(b.lastPlantedAt || '') || 0;
    if (tb !== ta) return tb - ta;
    return a.name.localeCompare(b.name);
  };

  const ngos = [];
  const individuals = [];
  for (const item of groups.values()) {
    if (item.category === 'ngo') ngos.push(item);
    else individuals.push(item);
  }

  ngos.sort(sortParticipants);
  individuals.sort(sortParticipants);
  ngos.forEach((item, idx) => { item.rank = idx + 1; });
  individuals.forEach((item, idx) => { item.rank = idx + 1; });

  const summarize = (list) => {
    const locSet = new Set();
    let trees = 0;
    let drives = 0;
    for (const item of list) {
      trees += item.trees;
      drives += item.drives;
      for (const l of item.locations) locSet.add(l.toLowerCase());
    }
    return {
      trees,
      participants: list.length,
      locations: locSet.size,
      drives,
    };
  };

  const ngoTotals = summarize(ngos);
  const indTotals = summarize(individuals);

  return {
    ngos,
    individuals,
    totals: {
      ngo: ngoTotals,
      individual: indTotals,
      allTrees: ngoTotals.trees + indTotals.trees,
    },
    updatedAt: updatedAt || new Date().toISOString(),
  };
}

function createStore(dataFile = DATA_FILE) {
  let writeQueue = Promise.resolve();

  function atomicWriteSync(records) {
    fs.mkdirSync(path.dirname(dataFile), { recursive: true });
    const tmpFile = `${dataFile}.tmp`;
    fs.writeFileSync(tmpFile, JSON.stringify(records, null, 2) + '\n', 'utf8');
    fs.renameSync(tmpFile, dataFile);
  }

  function loadRecords() {
    try {
      if (fs.existsSync(dataFile)) {
        const parsed = JSON.parse(fs.readFileSync(dataFile, 'utf8'));
        if (Array.isArray(parsed)) return parsed;
      }
    } catch (err) {
      console.warn('[leaderboard] Failed to read data file, seeding fresh store:', err.message);
    }
    const seeded = structuredClone(DEFAULT_SEED);
    atomicWriteSync(seeded);
    return seeded;
  }

  function saveRecords(records) {
    const snapshot = structuredClone(records);
    writeQueue = writeQueue.then(() => {
      atomicWriteSync(snapshot);
    });
    return writeQueue;
  }

  let records = loadRecords();

  function getLeaderboard() {
    return aggregate(records);
  }

  async function addEntry(payload) {
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
      throw badRequest('Request body must be a JSON object.');
    }

    const category = cleanText(payload.category).toLowerCase();
    if (category !== 'ngo' && category !== 'individual') {
      throw badRequest('Category must be "ngo" or "individual".');
    }

    const name = cleanText(payload.name);
    if (name.length < 2 || name.length > 80) {
      throw badRequest('Name must be between 2 and 80 characters.');
    }

    const trees = parseTrees(payload.trees);

    const location = cleanText(payload.location);
    if (location.length < 2 || location.length > 120) {
      throw badRequest('Location must be between 2 and 120 characters.');
    }

    const { lat, lon } = parseCoords(payload.lat, payload.lon);

    if (records.length >= MAX_RECORDS) {
      throw Object.assign(new Error('Leaderboard record limit reached.'), { status: 429 });
    }

    const entry = {
      id: crypto.randomUUID(),
      category,
      name,
      trees,
      location,
      lat,
      lon,
      createdAt: new Date().toISOString(),
    };

    const nextRecords = [...records, entry];
    await saveRecords(nextRecords);
    records = nextRecords;

    const leaderboard = aggregate(records);
    const list = category === 'ngo' ? leaderboard.ngos : leaderboard.individuals;
    const key = normalizeKey(category, name);
    const participant = list.find(item => item.key === key) || null;

    return { entry, participant, leaderboard };
  }

  function listRecords() {
    return structuredClone(records).sort((a, b) => compareByTimeAsc(b, a));
  }

  async function updateEntry(id, payload) {
    const cleanId = cleanText(id);
    const idx = records.findIndex(r => r.id === cleanId);
    if (idx === -1) {
      throw Object.assign(new Error('Leaderboard entry not found.'), { status: 404 });
    }
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
      throw badRequest('Request body must be a JSON object.');
    }

    const current = records[idx];
    const category = payload.category !== undefined
      ? cleanText(payload.category).toLowerCase()
      : current.category;
    if (category !== 'ngo' && category !== 'individual') {
      throw badRequest('Category must be "ngo" or "individual".');
    }

    const name = payload.name !== undefined ? cleanText(payload.name) : current.name;
    if (name.length < 2 || name.length > 80) {
      throw badRequest('Name must be between 2 and 80 characters.');
    }

    const trees = payload.trees !== undefined ? parseTrees(payload.trees) : current.trees;

    const location = payload.location !== undefined ? cleanText(payload.location) : current.location;
    if (location.length < 2 || location.length > 120) {
      throw badRequest('Location must be between 2 and 120 characters.');
    }

    let lat = current.lat ?? null;
    let lon = current.lon ?? null;
    if (payload.lat !== undefined || payload.lon !== undefined) {
      const parsed = parseCoords(payload.lat, payload.lon);
      lat = parsed.lat;
      lon = parsed.lon;
    }

    const updated = {
      id: current.id,
      category,
      name,
      trees,
      location,
      lat,
      lon,
      createdAt: current.createdAt,
    };

    const nextRecords = [...records];
    nextRecords[idx] = updated;
    await saveRecords(nextRecords);
    records = nextRecords;

    const leaderboard = aggregate(records);
    return { entry: updated, leaderboard, records: listRecords() };
  }

  async function deleteEntry(id) {
    const cleanId = cleanText(id);
    const idx = records.findIndex(r => r.id === cleanId);
    if (idx === -1) {
      throw Object.assign(new Error('Leaderboard entry not found.'), { status: 404 });
    }

    const nextRecords = records.filter((_, i) => i !== idx);
    await saveRecords(nextRecords);
    records = nextRecords;

    return {
      deletedId: cleanId,
      leaderboard: aggregate(records),
      records: listRecords(),
    };
  }

  async function resetEntries() {
    const nextRecords = structuredClone(DEFAULT_SEED);
    await saveRecords(nextRecords);
    records = nextRecords;
    return {
      leaderboard: aggregate(records),
      records: listRecords(),
    };
  }

  return { getLeaderboard, addEntry, listRecords, updateEntry, deleteEntry, resetEntries };
}

const defaultStore = createStore(DATA_FILE);

module.exports = {
  getLeaderboard: defaultStore.getLeaderboard,
  addEntry: defaultStore.addEntry,
  listRecords: defaultStore.listRecords,
  updateEntry: defaultStore.updateEntry,
  deleteEntry: defaultStore.deleteEntry,
  resetEntries: defaultStore.resetEntries,
  createStore,
  DEFAULT_SEED,
  DATA_FILE,
};
