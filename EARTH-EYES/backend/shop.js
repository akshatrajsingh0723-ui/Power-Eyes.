/**
 * Tree Shop Store (backend/shop.js)
 * =================================
 * Zero-dependency persistent JSON store for the admin-managed tree catalogue
 * (what users can buy and at what price, in Indian Rupees) and the public
 * orders placed against it. Only /admin27 edits the catalogue and order status;
 * the public site can read available products and place orders.
 *
 * Prices are stored and returned as whole/decimal numbers of INR (₹). Order
 * line prices and totals are ALWAYS recomputed from the live catalogue on the
 * server — a buyer can never set their own price.
 */
'use strict';

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const DATA_FILE = path.join(__dirname, 'data', 'shop.json');

const CURRENCY = 'INR';
const CURRENCY_SYMBOL = '₹';
const MAX_PRODUCTS = 500;
const MAX_ORDERS = 20000;
const MAX_PRICE = 1_000_000;      // ₹10,00,000 per sapling cap
const MAX_QTY = 100000;           // per line item
const MAX_ORDER_ITEMS = 50;       // distinct products per order
const ORDER_STATUSES = ['pending', 'confirmed', 'fulfilled', 'cancelled'];

const PRODUCT_TAGS = ['native', 'fruit', 'flowering', 'timber', 'medicinal', 'shade', 'other'];

const DEFAULT_CATALOG = [
  { id: 'tree-neem',     name: 'Neem',     scientificName: 'Azadirachta indica',  price: 80,  tag: 'medicinal', available: true, description: 'Hardy, fast-growing shade tree; natural pest repellent and very drought tolerant.' },
  { id: 'tree-peepal',   name: 'Peepal',   scientificName: 'Ficus religiosa',     price: 120, tag: 'native',    available: true, description: 'Long-lived sacred fig with a huge canopy and exceptional oxygen output.' },
  { id: 'tree-banyan',   name: 'Banyan',   scientificName: 'Ficus benghalensis',  price: 150, tag: 'shade',     available: true, description: 'Iconic spreading tree that creates dense habitat and deep shade.' },
  { id: 'tree-mango',    name: 'Mango',    scientificName: 'Mangifera indica',    price: 200, tag: 'fruit',     available: true, description: 'Evergreen fruit tree, excellent for agroforestry and household orchards.' },
  { id: 'tree-teak',     name: 'Teak',     scientificName: 'Tectona grandis',     price: 250, tag: 'timber',    available: true, description: 'Premium hardwood species for long-term timber plantations.' },
  { id: 'tree-bamboo',   name: 'Bamboo',   scientificName: 'Bambusa vulgaris',    price: 60,  tag: 'other',     available: true, description: 'Fastest-growing grass; rapid carbon capture and slope stabilisation.' },
  { id: 'tree-gulmohar', name: 'Gulmohar', scientificName: 'Delonix regia',       price: 90,  tag: 'flowering', available: true, description: 'Ornamental avenue tree with brilliant red-orange summer blooms.' },
  { id: 'tree-amla',     name: 'Amla',     scientificName: 'Phyllanthus emblica', price: 110, tag: 'fruit',     available: true, description: 'Indian gooseberry; vitamin-C rich fruit and resilient in poor soils.' },
  { id: 'tree-ashoka',   name: 'Ashoka',   scientificName: 'Saraca asoca',        price: 130, tag: 'flowering', available: true, description: 'Compact evergreen with fragrant flowers, ideal for urban planting.' },
  { id: 'tree-arjuna',   name: 'Arjuna',   scientificName: 'Terminalia arjuna',   price: 140, tag: 'native',    available: true, description: 'Riverbank native valued for soil binding and medicinal bark.' },
];

function cleanText(value) {
  return String(value ?? '')
    .replace(/[\u0000-\u001f\u007f]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function badRequest(message) {
  return Object.assign(new Error(message), { status: 400 });
}

function notFound(message) {
  return Object.assign(new Error(message), { status: 404 });
}

function isPlainObject(v) {
  return Boolean(v) && typeof v === 'object' && !Array.isArray(v);
}

function parsePrice(value) {
  const n = typeof value === 'number' ? value : Number(String(value ?? '').trim());
  if (!Number.isFinite(n) || n < 1 || n > MAX_PRICE) {
    throw badRequest(`Price must be a number between 1 and ${MAX_PRICE.toLocaleString('en-IN')} ${CURRENCY_SYMBOL}.`);
  }
  // Rupees with up to two decimal places (paise).
  return Math.round(n * 100) / 100;
}

function parseQty(value) {
  const n = typeof value === 'number' ? value : Number(String(value ?? '').trim());
  if (!Number.isInteger(n) || n < 1 || n > MAX_QTY) {
    throw badRequest(`Quantity must be a whole number between 1 and ${MAX_QTY.toLocaleString('en-IN')}.`);
  }
  return n;
}

function normalizeTag(value, fallback = 'other') {
  const t = cleanText(value).toLowerCase();
  return PRODUCT_TAGS.includes(t) ? t : fallback;
}

function round2(n) {
  return Math.round((Number(n) || 0) * 100) / 100;
}

function sanitizeProduct(payload, current = null) {
  if (!isPlainObject(payload)) throw badRequest('Product must be a JSON object.');

  const name = payload.name !== undefined ? cleanText(payload.name) : current?.name;
  if (!name || name.length < 2 || name.length > 80) {
    throw badRequest('Tree name must be between 2 and 80 characters.');
  }

  const scientificName = payload.scientificName !== undefined
    ? cleanText(payload.scientificName)
    : (current?.scientificName || '');
  if (scientificName.length > 120) throw badRequest('Scientific name is too long (max 120 characters).');

  const price = payload.price !== undefined ? parsePrice(payload.price) : current?.price;
  if (price === undefined) throw badRequest('Price is required.');

  const description = payload.description !== undefined
    ? cleanText(payload.description)
    : (current?.description || '');
  if (description.length > 400) throw badRequest('Description is too long (max 400 characters).');

  const tag = payload.tag !== undefined ? normalizeTag(payload.tag, current?.tag || 'other') : (current?.tag || 'other');

  let available = current?.available ?? true;
  if (payload.available !== undefined) {
    if (typeof payload.available !== 'boolean') throw badRequest('Availability must be true or false.');
    available = payload.available;
  }

  return { name, scientificName, price, description, tag, available };
}

function publicProduct(p) {
  return {
    id: p.id,
    name: p.name,
    scientificName: p.scientificName || '',
    price: p.price,
    description: p.description || '',
    tag: p.tag || 'other',
  };
}

function createStore(dataFile = DATA_FILE) {
  let writeQueue = Promise.resolve();

  function atomicWriteSync(data) {
    fs.mkdirSync(path.dirname(dataFile), { recursive: true });
    const tmpFile = `${dataFile}.tmp`;
    fs.writeFileSync(tmpFile, JSON.stringify(data, null, 2) + '\n', 'utf8');
    fs.renameSync(tmpFile, dataFile);
  }

  function seed() {
    return {
      products: structuredClone(DEFAULT_CATALOG).map(p => ({
        ...p,
        createdAt: new Date().toISOString(),
        updatedAt: new Date().toISOString(),
      })),
      orders: [],
    };
  }

  function load() {
    try {
      if (fs.existsSync(dataFile)) {
        const parsed = JSON.parse(fs.readFileSync(dataFile, 'utf8'));
        if (isPlainObject(parsed) && Array.isArray(parsed.products) && Array.isArray(parsed.orders)) {
          return parsed;
        }
      }
    } catch (err) {
      console.warn('[shop] Failed to read data file, seeding fresh store:', err.message);
    }
    const seeded = seed();
    atomicWriteSync(seeded);
    return seeded;
  }

  function save(data) {
    const snapshot = structuredClone(data);
    writeQueue = writeQueue.then(() => atomicWriteSync(snapshot));
    return writeQueue;
  }

  let db = load();

  // ---- Products ----

  function listProducts() {
    return structuredClone(db.products).sort((a, b) => {
      if (a.available !== b.available) return a.available ? -1 : 1;
      return a.name.localeCompare(b.name);
    });
  }

  function getCatalog() {
    const products = db.products
      .filter(p => p.available)
      .map(publicProduct)
      .sort((a, b) => a.name.localeCompare(b.name));
    return {
      products,
      currency: CURRENCY,
      currencySymbol: CURRENCY_SYMBOL,
      tags: PRODUCT_TAGS,
      updatedAt: new Date().toISOString(),
    };
  }

  async function addProduct(payload) {
    if (db.products.length >= MAX_PRODUCTS) {
      throw Object.assign(new Error('Product limit reached.'), { status: 429 });
    }
    const fields = sanitizeProduct(payload, null);
    const now = new Date().toISOString();
    const product = { id: `tree-${crypto.randomUUID()}`, ...fields, createdAt: now, updatedAt: now };
    db = { ...db, products: [...db.products, product] };
    await save(db);
    return { product: structuredClone(product), products: listProducts() };
  }

  async function updateProduct(id, payload) {
    const cleanId = cleanText(id);
    const idx = db.products.findIndex(p => p.id === cleanId);
    if (idx === -1) throw notFound('Tree not found in catalogue.');
    const current = db.products[idx];
    const fields = sanitizeProduct(payload, current);
    const updated = { ...current, ...fields, updatedAt: new Date().toISOString() };
    const products = [...db.products];
    products[idx] = updated;
    db = { ...db, products };
    await save(db);
    return { product: structuredClone(updated), products: listProducts() };
  }

  async function deleteProduct(id) {
    const cleanId = cleanText(id);
    const idx = db.products.findIndex(p => p.id === cleanId);
    if (idx === -1) throw notFound('Tree not found in catalogue.');
    db = { ...db, products: db.products.filter(p => p.id !== cleanId) };
    await save(db);
    return { deletedId: cleanId, products: listProducts() };
  }

  async function resetCatalog() {
    db = { ...db, products: seed().products };
    await save(db);
    return { products: listProducts() };
  }

  // ---- Orders ----

  function sanitizeOrderItems(rawItems) {
    if (!Array.isArray(rawItems) || !rawItems.length) {
      throw badRequest('An order must contain at least one tree.');
    }
    if (rawItems.length > MAX_ORDER_ITEMS) {
      throw badRequest(`An order cannot contain more than ${MAX_ORDER_ITEMS} different trees.`);
    }
    const byId = new Map();
    for (const raw of rawItems) {
      if (!isPlainObject(raw)) throw badRequest('Each order item must be an object.');
      const productId = cleanText(raw.productId || raw.id);
      const qty = parseQty(raw.qty ?? raw.quantity);
      const product = db.products.find(p => p.id === productId);
      if (!product) throw badRequest(`Tree "${productId}" is not in the catalogue.`);
      if (!product.available) throw badRequest(`"${product.name}" is no longer available for purchase.`);
      // Merge duplicate lines for the same product.
      byId.set(productId, (byId.get(productId) || 0) + qty);
    }
    const items = [];
    let subtotal = 0;
    for (const [productId, qty] of byId) {
      if (qty > MAX_QTY) throw badRequest(`Quantity for a single tree cannot exceed ${MAX_QTY.toLocaleString('en-IN')}.`);
      const product = db.products.find(p => p.id === productId);
      const lineTotal = round2(product.price * qty);
      subtotal = round2(subtotal + lineTotal);
      items.push({
        productId,
        name: product.name,
        scientificName: product.scientificName || '',
        price: product.price,  // recomputed from live catalogue — never trusted from client
        qty,
        lineTotal,
      });
    }
    return { items, subtotal };
  }

  async function placeOrder(payload) {
    if (!isPlainObject(payload)) throw badRequest('Order must be a JSON object.');
    if (db.orders.length >= MAX_ORDERS) {
      throw Object.assign(new Error('Order limit reached. Please try again later.'), { status: 429 });
    }

    const buyerName = cleanText(payload.buyerName || payload.name);
    if (buyerName.length < 2 || buyerName.length > 80) {
      throw badRequest('Your name must be between 2 and 80 characters.');
    }

    const contact = cleanText(payload.contact);
    if (contact.length < 5 || contact.length > 120) {
      throw badRequest('Enter a contact email or phone number (5 to 120 characters).');
    }
    // Light sanity check: must look like an email or a phone number.
    const looksEmail = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(contact);
    const looksPhone = /^[+()\d][\d\s()+-]{4,}$/.test(contact);
    if (!looksEmail && !looksPhone) {
      throw badRequest('Contact must be a valid email address or phone number.');
    }

    const buyerType = cleanText(payload.buyerType).toLowerCase() === 'ngo' ? 'ngo' : 'individual';

    const location = payload.location !== undefined ? cleanText(payload.location) : '';
    if (location.length > 120) throw badRequest('Location is too long (max 120 characters).');

    const note = payload.note !== undefined ? cleanText(payload.note) : '';
    if (note.length > 300) throw badRequest('Note is too long (max 300 characters).');

    const { items, subtotal } = sanitizeOrderItems(payload.items);

    const order = {
      id: crypto.randomUUID(),
      reference: `EE-${Date.now().toString(36).toUpperCase()}-${crypto.randomUUID().slice(0, 4).toUpperCase()}`,
      buyerName,
      buyerType,
      contact,
      location,
      note,
      items,
      subtotal,
      total: subtotal,
      currency: CURRENCY,
      currencySymbol: CURRENCY_SYMBOL,
      totalTrees: items.reduce((s, i) => s + i.qty, 0),
      status: 'pending',
      createdAt: new Date().toISOString(),
    };

    db = { ...db, orders: [...db.orders, order] };
    await save(db);
    return { order: structuredClone(order) };
  }

  function listOrders() {
    return structuredClone(db.orders).sort((a, b) => {
      const ta = Date.parse(a.createdAt || '') || 0;
      const tb = Date.parse(b.createdAt || '') || 0;
      return tb - ta;
    });
  }

  async function updateOrderStatus(id, status) {
    const cleanId = cleanText(id);
    const idx = db.orders.findIndex(o => o.id === cleanId);
    if (idx === -1) throw notFound('Order not found.');
    const next = cleanText(status).toLowerCase();
    if (!ORDER_STATUSES.includes(next)) {
      throw badRequest(`Status must be one of: ${ORDER_STATUSES.join(', ')}.`);
    }
    const orders = [...db.orders];
    orders[idx] = { ...orders[idx], status: next, updatedAt: new Date().toISOString() };
    db = { ...db, orders };
    await save(db);
    return { order: structuredClone(orders[idx]), orders: listOrders() };
  }

  async function deleteOrder(id) {
    const cleanId = cleanText(id);
    const idx = db.orders.findIndex(o => o.id === cleanId);
    if (idx === -1) throw notFound('Order not found.');
    db = { ...db, orders: db.orders.filter(o => o.id !== cleanId) };
    await save(db);
    return { deletedId: cleanId, orders: listOrders() };
  }

  function getStats() {
    const products = db.products;
    const orders = db.orders;
    const revenue = orders
      .filter(o => o.status !== 'cancelled')
      .reduce((s, o) => round2(s + (Number(o.total) || 0)), 0);
    const treesOrdered = orders
      .filter(o => o.status !== 'cancelled')
      .reduce((s, o) => s + (Number(o.totalTrees) || 0), 0);
    const byStatus = ORDER_STATUSES.reduce((acc, st) => {
      acc[st] = orders.filter(o => o.status === st).length;
      return acc;
    }, {});
    return {
      products: products.length,
      availableProducts: products.filter(p => p.available).length,
      orders: orders.length,
      pendingOrders: byStatus.pending || 0,
      byStatus,
      revenue,
      treesOrdered,
      currency: CURRENCY,
      currencySymbol: CURRENCY_SYMBOL,
    };
  }

  return {
    // products
    listProducts, getCatalog, addProduct, updateProduct, deleteProduct, resetCatalog,
    // orders
    placeOrder, listOrders, updateOrderStatus, deleteOrder,
    // misc
    getStats,
  };
}

const defaultStore = createStore(DATA_FILE);

module.exports = {
  listProducts: defaultStore.listProducts,
  getCatalog: defaultStore.getCatalog,
  addProduct: defaultStore.addProduct,
  updateProduct: defaultStore.updateProduct,
  deleteProduct: defaultStore.deleteProduct,
  resetCatalog: defaultStore.resetCatalog,
  placeOrder: defaultStore.placeOrder,
  listOrders: defaultStore.listOrders,
  updateOrderStatus: defaultStore.updateOrderStatus,
  deleteOrder: defaultStore.deleteOrder,
  getStats: defaultStore.getStats,
  createStore,
  DEFAULT_CATALOG,
  ORDER_STATUSES,
  PRODUCT_TAGS,
  CURRENCY,
  CURRENCY_SYMBOL,
  DATA_FILE,
};
