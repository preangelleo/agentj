import {oklch, valid} from './palette-color.js';
import {DEFAULT_CARD_PALETTE} from './jcard-default-palette.js';

export const MIN_ADJ = 0.07;
// Older hosts allow a user card named terminal alongside the system terminal.
export const TERMINAL_COLOR_ID = 'system:terminal';
const BLACK_CARD = '#2c2b26';  // Named Noir in the brand palette.
const validId = id => id === TERMINAL_COLOR_ID || (typeof id === 'string' && /^[a-z][a-z0-9-]{1,31}$/.test(id));
const available = new Set(DEFAULT_CARD_PALETTE);

function lab(fill) {
 const {l,c,h} = oklch(fill);
 const angle = h * Math.PI / 180;
 return [l, c * Math.cos(angle), c * Math.sin(angle)];
}

export function distance(a,b) {
 const x = lab(a), y = lab(b);
 return Math.hypot(x[0]-y[0], x[1]-y[1], x[2]-y[2]);
}

const clears = (fill, neighbours) => neighbours.every(other => distance(fill,other) >= MIN_ADJ);

function restore(key) {
 const fills = new Map();
 try {
  const raw = JSON.parse(localStorage.getItem(key)) || {};
  const used = new Set();
  const source = raw.fills && typeof raw.fills === 'object' ? raw.fills : raw;
  for (const [id,fill] of Object.entries(source)) {
   if (!validId(id) || id === 'agentj' || !available.has(fill) || used.has(fill)) continue;
   fills.set(id,fill);
   used.add(fill);
  }
  const order = Array.isArray(raw.order) ? [...new Set(raw.order.filter(validId))] : [];
  return {fills,order};
 } catch { return {fills,order:[]}; }
}

// The host supplies ordered snapshots. Preserve the largest unchanged subsequence.
function movedCards(previous, next, needsRepair) {
 const positions = new Map(previous.map((id,i) => [id,i]));
 const common = next.filter(id => positions.has(id));
 if (common.every((id,i) => i === 0 || positions.get(common[i-1]) < positions.get(id))) return [];
 const runs = common.map(id => ({length:1, conflicts:Number(needsRepair(id)), parent:-1}));
 let best = 0;
 for (const [i,id] of common.entries()) {
  const ownConflict = runs[i].conflicts;
  for (let j=0;j<i;j++) {
   if (positions.get(common[j]) >= positions.get(id)) continue;
   const length = runs[j].length + 1, conflicts = runs[j].conflicts + ownConflict;
   if (prefer(length,conflicts,runs[i])) runs[i] = {length,conflicts,parent:j};
  }
  if (prefer(runs[i].length,runs[i].conflicts,runs[best])) best = i;
 }
 const stationary = new Set();
 for (let i=best;i>=0;i=runs[i].parent) stationary.add(common[i]);
 return common.filter(id => !stationary.has(id));

 // Adjacent swaps have two equally valid interpretations in a snapshot. Leave
 // an editable card with a new conflict outside the stationary set when possible.
 function prefer(length,conflicts,run) {
  return length > run.length || (length === run.length && conflicts < run.conflicts);
 }
}

// Display preferences belong to the current remote and are isolated by paired host.
export class DefaultCardColors {
 #key;
 #fills;
 #order;
 constructor(host) {
  this.#key = host && 'aj.card-default-colors.v1.' + host;
  const {fills,order} = this.#key ? restore(this.#key) : {fills:new Map(),order:[]};
  this.#fills = fills;
  this.#order = order;
 }
 get(id) {
  return id === 'agentj' ? BLACK_CARD : this.#fills.get(id);
 }
 assign(ids, knownIds, custom, complete = true, swatches = []) {
  ids = [...new Set(ids.filter(validId))];
  const displayed = [...new Set([...ids, ...swatches.filter(validId)])];
  const fills = this.#fills;
  const used = new Set(fills.values());
  const explicit = id => valid(custom[id]);
  const fixed = id => id === 'agentj' || explicit(id);
  const effective = id => explicit(id) ? custom[id].toLowerCase() : this.get(id);
  const customFills = new Set(displayed.filter(explicit).map(effective));
  const needed = displayed.filter(id => !this.get(id));
  let changed = false;
  // Old cards in the current catalog keep their slots even when switched off.
  if (complete && knownIds && used.size + needed.length > DEFAULT_CARD_PALETTE.length) {
   const known = new Set([...knownIds,...ids]);
   for (const [id,fill] of fills) {
    if (known.has(id)) continue;
    fills.delete(id);
    used.delete(fill);
    changed = true;
   }
  }
  const nearby = (id, offset) => {
   const i = ids.indexOf(id);
   if (i < 0) return [];  // Settings swatches for off cards are outside deck adjacency.
   return [ids[i-offset],ids[i+offset]].filter(Boolean);
  };
  const neighbourFills = (id, offset) => nearby(id,offset).map(effective).filter(Boolean);
  const free = () => DEFAULT_CARD_PALETTE.filter(fill => !used.has(fill) && !customFills.has(fill));
  const store = (id,fill) => {
   if (!fill || fill === this.get(id)) return;
   used.delete(this.get(id));
   fills.set(id,fill);
   used.add(fill);
   changed = true;
  };

  for (const id of needed) {
   const unused = free();
   const neighbours = neighbourFills(id,1), across = neighbourFills(id,2);
   store(id,unused.find(fill => clears(fill,neighbours) && clears(fill,across))
    || unused.find(fill => clears(fill,neighbours))
    || unused[0]);
  }

  if (complete && (ids.length !== this.#order.length || ids.some((id,i) => id !== this.#order[i]))) {
   const prior = new Set(this.#order);
   const conflict = (a,b) => effective(a) && effective(b) && !clears(effective(a),[effective(b)]);
   const moved = new Set(movedCards(this.#order,ids,id => {
    const i = this.#order.indexOf(id);
    return !fixed(id) && nearby(id,1).some(other =>
     other !== this.#order[i-1] && other !== this.#order[i+1] && conflict(id,other)
    );
   }));
   const priority = moved.size ? moved : new Set(ids.filter(id => !prior.has(id)));
   // A move may also expose a conflict at the old position. Resolve every
   // conflicting pair in the new order, preferring the moved default card.
   // Switch-only updates keep unrelated cards fixed.
   if (prior.size) {
    for (let i=1;i<ids.length;i++) {
     const pair = [ids[i],ids[i-1]];
     if (!moved.size && !pair.some(id => priority.has(id))) continue;
     if (!conflict(...pair)) continue;
     const editable = pair.filter(id => !fixed(id));
     const id = editable.find(id => priority.has(id)) || editable[0];
     if (!id) continue;
     const neighbours = neighbourFills(id,1);
     store(id,free().find(fill => clears(fill,neighbours)));
    }
   }
   this.#order = ids;
   changed = true;
  }

  if (changed && this.#key) {
   try {
    localStorage.setItem(this.#key,JSON.stringify({fills:Object.fromEntries(fills),order:this.#order}));
   } catch {}
  }
 }
}
