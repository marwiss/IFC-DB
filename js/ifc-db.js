// This file was generated with the assistance of an AI coding tool.
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// IFC-DB in JavaScript: the graph a file becomes, the paths to a record, and whether two files hold the same model.
//
// A twin of the Python package, written to give the same answers: `records` is `ifc_db.convert.convert_lossless`
// record for record, `graph` is the graph the importer makes of those records, `resolve`, `canonicalPath` and
// `unreachable` are `ifc_db.paths`, and `compare` is `ifc_db.equivalence.compare`. The STEP reader and writer are
// `ifc_db.step`, the values `ifc_db.lossless`, and the schema `ifc_db.schema`, from tables written out of IfcOpenShell
// (ifc-db-tables.js). A test in tests/test_js_twin.py runs both on the same files and compares them.
//
// Plain ES2022 without dependencies. In Node: `require('./ifc-db.js')`, which loads ifc-db-tables.js beside it. In a
// browser or a worker, as classic scripts: ifc-db-tables.js first, then this file, which sets `IfcDb`.
(function (root, factory) {
  'use strict';
  if (typeof module === 'object' && module.exports) {
    module.exports = factory(function () { return require('./ifc-db-tables.js'); });
  } else {
    root.IfcDb = factory(function () { return root.IfcDbTables; });
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function (loadTables) {
  'use strict';

  // ---- errors ----------------------------------------------------------------------------------------------------------

  /** The file is not an exchange structure the reader can stand behind (Python's StepError). */
  class StepError extends Error {
    constructor(message) { super(message); this.name = 'StepError'; }
  }
  /** A file could not be converted (Python's ConversionError). */
  class ConversionError extends Error {
    constructor(message) { super(message); this.name = 'ConversionError'; }
  }
  /** A path does not lead to one node of the model (Python's PathError). */
  class PathError extends Error {
    constructor(message) { super(message); this.name = 'PathError'; }
  }

  // ---- Python's values -------------------------------------------------------------------------------------------------

  /** A REAL, kept apart from an INTEGER as Python keeps a float apart from an int, so that JSON writes it as Python does. */
  class PyFloat {
    constructor(value) { this.value = value; }
    valueOf() { return this.value; }
    toJSON() { return this.value; }
  }

  /** A typed value such as IFCLABEL('x'): its keyword and its parameters (Python's tuple). */
  class Typed {
    constructor(keyword, parameters) { this.k = keyword; this.p = parameters; }
  }

  const MAX_INT64 = (1n << 63n);
  const INT_DIGITS = 4300; // Python reads no integer of more digits

  function intValue(big) {
    return big >= BigInt(Number.MIN_SAFE_INTEGER) && big <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(big) : big;
  }

  function pyType(value) {
    if (value instanceof PyFloat) return 'float';
    if (typeof value === 'number' || typeof value === 'bigint') return 'int';
    if (typeof value === 'boolean') return 'bool';
    if (typeof value === 'string') return 'str';
    return typeof value;
  }

  /** Python's repr of a float. */
  function floatRepr(x) {
    if (x !== x) return 'nan';
    if (x === Infinity) return 'inf';
    if (x === -Infinity) return '-inf';
    if (x === 0) return Object.is(x, -0) ? '-0.0' : '0.0';
    const sign = x < 0 ? '-' : '';
    const text = Math.abs(x).toExponential();
    const at = text.indexOf('e');
    const digits = text.slice(0, at).replace('.', '');
    const exponent = Number(text.slice(at + 1));
    if (exponent >= -4 && exponent < 16) {
      if (exponent < 0) return sign + '0.' + '0'.repeat(-exponent - 1) + digits;
      const whole = digits.length > exponent + 1 ? digits.slice(0, exponent + 1) : digits + '0'.repeat(exponent + 1 - digits.length);
      const fraction = digits.length > exponent + 1 ? digits.slice(exponent + 1) : '0';
      return sign + whole + '.' + fraction;
    }
    const mantissa = digits.length > 1 ? digits[0] + '.' + digits.slice(1) : digits;
    const size = Math.abs(exponent);
    return sign + mantissa + 'e' + (exponent < 0 ? '-' : '+') + (size < 10 ? '0' + size : String(size));
  }

  const BITS = new DataView(new ArrayBuffer(8));

  /** Python's float.hex(). */
  function floatHex(x) {
    if (x !== x) return 'nan';
    if (x === Infinity) return 'inf';
    if (x === -Infinity) return '-inf';
    BITS.setFloat64(0, x);
    const high = BITS.getUint32(0);
    const low = BITS.getUint32(4);
    const sign = high >>> 31 ? '-' : '';
    const exponent = (high >>> 20) & 0x7ff;
    const mantissa = (high & 0xfffff).toString(16).padStart(5, '0') + low.toString(16).padStart(8, '0');
    if (exponent === 0) return mantissa === '0000000000000' ? sign + '0x0.0p+0' : sign + '0x0.' + mantissa + 'p-1022';
    const power = exponent - 1023;
    return sign + '0x1.' + mantissa + 'p' + (power < 0 ? '-' : '+') + Math.abs(power);
  }

  /** float.fromhex() for what floatHex writes. */
  function floatFromHex(text) {
    const negative = text[0] === '-';
    const rest = negative ? text.slice(1) : text;
    if (rest === 'inf') return negative ? -Infinity : Infinity;
    if (rest === 'nan') return NaN;
    const found = /^0x([01])\.([0-9a-f]+)p([+-]\d+)$/.exec(rest);
    if (!found) throw new Error('not a hexadecimal float: ' + text);
    const fraction = found[2].padEnd(13, '0');
    let high = parseInt(fraction.slice(0, 5), 16);
    const low = parseInt(fraction.slice(5, 13), 16);
    if (found[1] === '1') high |= (Number(found[3]) + 1023) << 20;
    if (negative) high |= 0x80000000;
    BITS.setUint32(0, high >>> 0);
    BITS.setUint32(4, low >>> 0);
    return BITS.getFloat64(0);
  }

  /** Python's sum() of floats from 3.12 on, which compensates as Neumaier does. */
  function pySum(values) {
    if (!values.length) return 0;
    let total = 0 + values[0];
    let compensation = 0;
    for (let i = 1; i < values.length; i++) {
      const x = values[i];
      const t = total + x;
      if (Math.abs(total) >= Math.abs(x)) compensation += (total - t) + x;
      else compensation += (x - t) + total;
      total = t;
    }
    if (compensation && Number.isFinite(compensation)) total += compensation;
    return total;
  }

  function hex4(code) { return code.toString(16).padStart(4, '0'); }

  function jsonString(text) {
    let out = '"';
    for (let i = 0; i < text.length; i++) {
      const c = text.charCodeAt(i);
      if (c === 0x22) out += '\\"';
      else if (c === 0x5c) out += '\\\\';
      else if (c === 0x0a) out += '\\n';
      else if (c === 0x0d) out += '\\r';
      else if (c === 0x09) out += '\\t';
      else if (c === 0x08) out += '\\b';
      else if (c === 0x0c) out += '\\f';
      else if (c < 0x20 || c > 0x7e) out += '\\u' + hex4(c);
      else out += text[i];
    }
    return out + '"';
  }

  /** Python's json.dumps: ASCII only, with ", " and ": " between items, and floats written as Python writes them. */
  function dumps(value, sortKeys) {
    if (value === null || value === undefined) return 'null';
    if (value === true) return 'true';
    if (value === false) return 'false';
    if (value instanceof PyFloat) {
      const x = value.value;
      if (x !== x) return 'NaN';
      if (x === Infinity) return 'Infinity';
      if (x === -Infinity) return '-Infinity';
      return floatRepr(x);
    }
    if (typeof value === 'number') return Number.isInteger(value) && !Object.is(value, -0) ? String(value) : floatRepr(value);
    if (typeof value === 'bigint') return value.toString();
    if (typeof value === 'string') return jsonString(value);
    if (Array.isArray(value)) return '[' + value.map(function (item) { return dumps(item, sortKeys); }).join(', ') + ']';
    const keys = Object.keys(value);
    if (sortKeys) keys.sort(compareStrings);
    return '{' + keys.map(function (key) { return jsonString(key) + ': ' + dumps(value[key], sortKeys); }).join(', ') + '}';
  }

  /** Strings in the order of their code points, as Python orders them. */
  function compareStrings(a, b) {
    if (a === b) return 0;
    const n = Math.min(a.length, b.length);
    for (let i = 0; i < n;) {
      const x = a.codePointAt(i);
      const y = b.codePointAt(i);
      if (x !== y) return x < y ? -1 : 1;
      i += x > 0xffff ? 2 : 1;
    }
    return a.length < b.length ? -1 : a.length > b.length ? 1 : 0;
  }

  function compareBinary(a, b) { return a < b ? -1 : a > b ? 1 : 0; }

  /** Python's repr of bytes, for what a binary string holds. */
  function bytesRepr(bytes) {
    const quote = bytes.indexOf("'") >= 0 && bytes.indexOf('"') < 0 ? '"' : "'";
    let out = 'b' + quote;
    for (let i = 0; i < bytes.length; i++) {
      const c = bytes.charCodeAt(i);
      if (c === 0x5c) out += '\\\\';
      else if (bytes[i] === quote) out += '\\' + quote;
      else if (c === 0x09) out += '\\t';
      else if (c === 0x0a) out += '\\n';
      else if (c === 0x0d) out += '\\r';
      else if (c < 0x20 || c >= 0x7f) out += '\\x' + c.toString(16).padStart(2, '0');
      else out += bytes[i];
    }
    return out + quote;
  }

  const NOT_PRINTABLE = /[\p{C}\p{Z}]/u;

  /** Python's repr of a str. */
  function strRepr(text) {
    const quote = text.indexOf("'") >= 0 && text.indexOf('"') < 0 ? '"' : "'";
    let out = quote;
    for (const ch of text) {
      const c = ch.codePointAt(0);
      if (ch === '\\') out += '\\\\';
      else if (ch === quote) out += '\\' + quote;
      else if (c === 0x09) out += '\\t';
      else if (c === 0x0a) out += '\\n';
      else if (c === 0x0d) out += '\\r';
      else if (c < 0x20 || c === 0x7f) out += '\\x' + c.toString(16).padStart(2, '0');
      else if (c < 0x7f) out += ch;
      else if (!NOT_PRINTABLE.test(ch)) out += ch;
      else if (c < 0x100) out += '\\x' + c.toString(16).padStart(2, '0');
      else if (c < 0x10000) out += '\\u' + hex4(c);
      else out += '\\U' + c.toString(16).padStart(8, '0');
    }
    return out + quote;
  }

  // ---- bytes as binary strings -----------------------------------------------------------------------------------------
  // A file is held as a string with one character per byte, so that what Python does with bytes can be done the same way.

  /** The bytes of a file as a binary string: a Uint8Array, an ArrayBuffer, or a string, which is taken as UTF-8. */
  function binaryOf(input) {
    let bytes = input;
    if (typeof input === 'string') bytes = new TextEncoder().encode(input);
    else if (input instanceof ArrayBuffer) bytes = new Uint8Array(input);
    else if (ArrayBuffer.isView(input)) bytes = new Uint8Array(input.buffer, input.byteOffset, input.byteLength);
    else throw new TypeError('a file is bytes: a Uint8Array, an ArrayBuffer or a string');
    const parts = [];
    for (let at = 0; at < bytes.length; at += 0x8000) {
      parts.push(String.fromCharCode.apply(null, bytes.subarray(at, Math.min(at + 0x8000, bytes.length))));
    }
    return parts.join('');
  }

  function bytesOf(binary) {
    const out = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) out[i] = binary.charCodeAt(i);
    return out;
  }

  /** UTF-8 with surrogates let through, as Python's "surrogatepass" writes it: code points to a binary string. */
  function utf8OfCodePoints(points) {
    let out = '';
    for (const c of points) {
      if (c < 0x80) out += String.fromCharCode(c);
      else if (c < 0x800) out += String.fromCharCode(0xc0 | (c >> 6), 0x80 | (c & 0x3f));
      else if (c < 0x10000) out += String.fromCharCode(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 0x3f), 0x80 | (c & 0x3f));
      else out += String.fromCharCode(0xf0 | (c >> 18), 0x80 | ((c >> 12) & 0x3f), 0x80 | ((c >> 6) & 0x3f), 0x80 | (c & 0x3f));
    }
    return out;
  }

  /** The code points of a JavaScript string, a surrogate pair as one. */
  function codePointsOf(text) {
    const out = [];
    for (const ch of text) out.push(ch.codePointAt(0));
    return out;
  }

  /** The code points of UTF-8 written with surrogatepass, each surrogate one code point as Python has it. */
  function codePointsOfUtf8(binary) {
    const out = [];
    for (let i = 0; i < binary.length;) {
      const c = binary.charCodeAt(i);
      if (c < 0x80) { out.push(c); i += 1; } else if (c < 0xe0) {
        out.push(((c & 0x1f) << 6) | (binary.charCodeAt(i + 1) & 0x3f)); i += 2;
      } else if (c < 0xf0) {
        out.push(((c & 0x0f) << 12) | ((binary.charCodeAt(i + 1) & 0x3f) << 6) | (binary.charCodeAt(i + 2) & 0x3f)); i += 3;
      } else {
        out.push(((c & 0x07) << 18) | ((binary.charCodeAt(i + 1) & 0x3f) << 12) | ((binary.charCodeAt(i + 2) & 0x3f) << 6) |
          (binary.charCodeAt(i + 3) & 0x3f));
        i += 4;
      }
    }
    return out;
  }

  function textOfCodePoints(points) {
    let out = '';
    for (const c of points) out += c > 0xffff ? String.fromCodePoint(c) : String.fromCharCode(c);
    return out;
  }

  // ---- the STEP reader (ifc_db.step) ------------------------------------------------------------------------------------

  const MAX_NESTING = 32;
  const BYTE_ORDER_MARK = '\xef\xbb\xbf';

  function isSpace(c) { return c === 32 || (c >= 9 && c <= 13); }
  function isDigit(c) { return c >= 48 && c <= 57; }
  function strip(text) {
    let start = 0;
    let end = text.length;
    while (start < end && isSpace(text.charCodeAt(start))) start++;
    while (end > start && isSpace(text.charCodeAt(end - 1))) end--;
    return text.slice(start, end);
  }

  /** One statement from `position` on, as step.py's _STATEMENT matches it: its id, where its body is, and where it ends. */
  function statementAt(data, position) {
    const n = data.length;
    let i = position;
    for (;;) {
      const c = data.charCodeAt(i);
      if (isSpace(c)) { i++; continue; }
      if (c === 47 && data.charCodeAt(i + 1) === 42) {
        const close = data.indexOf('*/', i + 2);
        if (close < 0) break;
        i = close + 2;
        continue;
      }
      break;
    }
    let id = null;
    let j = i;
    if (data.charCodeAt(j) === 35) {
      let k = j + 1;
      while (isDigit(data.charCodeAt(k))) k++;
      if (k > j + 1) {
        let m = k;
        while (isSpace(data.charCodeAt(m))) m++;
        if (data.charCodeAt(m) === 61) {
          m++;
          while (isSpace(data.charCodeAt(m))) m++;
          id = data.slice(j + 1, k);
          j = m;
        }
      }
    }
    const start = j;
    while (j < n) {
      const c = data.charCodeAt(j);
      if (c === 59) break;
      if (c === 39 || c === 34) {
        const close = data.indexOf(c === 39 ? "'" : '"', j + 1);
        if (close < 0) break;
        j = close + 1;
        continue;
      }
      if (c === 47) {
        if (data.charCodeAt(j + 1) !== 42) break;
        const close = data.indexOf('*/', j + 2);
        if (close < 0) break;
        j = close + 2;
        continue;
      }
      j++;
    }
    if (data.charCodeAt(j) !== 59) return null;
    return { id: id, start: start, end: j, stop: j + 1 };
  }

  const TOKEN = /'(?=([^']*(?:''[^']*)*))\1'|"[^"]*"|#\d+|[+-]?\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.[A-Za-z0-9_]+\.|!?[A-Za-z_][A-Za-z0-9_]*|\/\*[\s\S]*?\*\/|[^\x09-\x0d\x20]/g;
  const ESCAPE = /\\\\|\\P([A-I])\\|\\S\\([\s\S])|\\X\\([0-9A-F]{2})|\\X2\\((?:[0-9A-F]{4})*)\\X0\\|\\X4\\((?:[0-9A-F]{8})*)\\X0\\/g;
  const NUMBER_START = '+-0123456789';
  const KEYWORD_START = /^[A-Za-z_!]/;
  const KEYWORD_AT = /[\x09-\x0d\x20]*(!?[A-Za-z_][A-Za-z0-9_]*)/y;

  /** The code points of a string that holds escapes. A backslash that starts no escape stands for itself. */
  function decodedEscapes(inner) {
    const pages = loadTables().codePages;
    const out = [];
    let position = 0;
    let page = '1';
    ESCAPE.lastIndex = 0;
    let match;
    while ((match = ESCAPE.exec(inner)) !== null) {
      for (let i = position; i < match.index; i++) out.push(inner.charCodeAt(i));
      position = ESCAPE.lastIndex;
      if (match[1] !== undefined) page = String(match[1].charCodeAt(0) - 0x40);
      else if (match[2] !== undefined) out.push(pages[page].charCodeAt(match[2].charCodeAt(0)));
      else if (match[3] !== undefined) out.push(parseInt(match[3], 16));
      else if (match[4] !== undefined) {
        const units = [];
        for (let i = 0; i < match[4].length; i += 4) units.push(parseInt(match[4].slice(i, i + 4), 16));
        for (let i = 0; i < units.length; i++) {
          const unit = units[i];
          const next = units[i + 1];
          if (unit >= 0xd800 && unit <= 0xdbff && next >= 0xdc00 && next <= 0xdfff) {
            out.push(0x10000 + ((unit - 0xd800) << 10) + (next - 0xdc00));
            i++;
          } else out.push(unit);
        }
      } else if (match[5] !== undefined) {
        for (let i = 0; i < match[5].length; i += 8) {
          const c = parseInt(match[5].slice(i, i + 8), 16);
          if (c > 0x10ffff) throw new StepError('a \\X4\\ escape names no character');
          out.push(c);
        }
      } else out.push(0x5c);
    }
    for (let i = position; i < inner.length; i++) out.push(inner.charCodeAt(i));
    return out;
  }

  /** The canonical form of a string, from its code points or from a JavaScript string. */
  function stringAtom(text) {
    const encoded = utf8OfCodePoints(typeof text === 'string' ? codePointsOf(text) : text);
    return 's' + encoded.length + ':' + encoded;
  }

  function atomContent(atom) { return atom.slice(atom.indexOf(':') + 1); }

  /** The text of a string atom, and whether it holds what a database cannot keep: NUL, or half of a surrogate pair. */
  function stringOfAtom(atom) {
    const points = codePointsOfUtf8(atomContent(atom));
    let unstorable = false;
    for (const c of points) if (c === 0 || (c >= 0xd800 && c <= 0xdfff)) unstorable = true;
    return { text: textOfCodePoints(points), points: points, unstorable: unstorable };
  }

  function stringToken(token) {
    let inner = token.slice(1, -1);
    if (inner.indexOf("''") >= 0) inner = inner.split("''").join("'");
    if (/[^\x00-\x7f]/.test(inner)) return 'x' + inner.length + ':' + inner;
    if (inner.indexOf('\\') >= 0) return stringAtom(decodedEscapes(inner));
    return 's' + inner.length + ':' + inner;
  }

  function digitCount(token) { return token.replace(/^[+-]/, '').length; }

  function numberToken(token) {
    if (/[.eE]/.test(token)) return 'r' + floatHex(Number(token));
    if (!/\d/.test(token) || digitCount(token) > INT_DIGITS) throw new StepError('a number cannot be read');
    return 'i' + BigInt(token).toString();
  }

  function instanceId(digits) {
    if (digits.length > INT_DIGITS) throw new StepError('an instance id cannot be read');
    const big = BigInt(digits);
    if (big > MAX_INT64 - 1n) throw new StepError('the instance id ' + bytesRepr(digits.slice(0, 40)) + ' is too large');
    if (big > BigInt(Number.MAX_SAFE_INTEGER)) {
      throw new StepError('the instance id ' + bytesRepr(digits.slice(0, 40)) + ' is too large for JavaScript');
    }
    return Number(big);
  }

  const ENDS_EARLY = {};

  function tokensOf(body) {
    const tokens = [];
    TOKEN.lastIndex = 0;
    let match;
    while ((match = TOKEN.exec(body)) !== null) tokens.push(match[0]);
    return body.indexOf('/*') >= 0 ? tokens.filter(function (token) { return token.slice(0, 2) !== '/*'; }) : tokens;
  }

  function tokenAt(tokens, index) {
    if (index >= tokens.length) throw ENDS_EARLY;
    return tokens[index];
  }

  function parameters(tokens, index, depth) {
    if (depth > MAX_NESTING) throw new StepError('parameters are nested deeper than ' + MAX_NESTING + ' levels');
    const items = [];
    if (tokenAt(tokens, index) === ')') return [items, index + 1];
    for (;;) {
      let token = tokenAt(tokens, index);
      index += 1;
      const first = token[0];
      if (NUMBER_START.indexOf(first) >= 0) items.push(numberToken(token));
      else if (first === '#') items.push(instanceId(token.slice(1)));
      else if (first === "'") items.push(stringToken(token));
      else if (first === '(') {
        const nested = parameters(tokens, index, depth + 1);
        items.push(nested[0]);
        index = nested[1];
      } else if (token === '$' || token === '*' || first === '"' || (first === '.' && token.length > 1)) items.push(token);
      else if (KEYWORD_START.test(first)) {
        if (tokenAt(tokens, index) !== '(') throw new StepError(bytesRepr(token) + ' is not followed by parameters');
        const nested = parameters(tokens, index + 1, depth + 1);
        items.push(new Typed(token.toUpperCase(), nested[0]));
        index = nested[1];
      } else throw new StepError(bytesRepr(token) + ' cannot stand where a value should');
      token = tokenAt(tokens, index);
      index += 1;
      if (token === ',') continue;
      if (token === ')') return [items, index];
      throw new StepError(bytesRepr(token) + ' cannot follow a value');
    }
  }

  function keywordAndParameters(tokens, index) {
    const keyword = tokenAt(tokens, index);
    if (!KEYWORD_START.test(keyword[0])) throw new StepError(bytesRepr(keyword) + ' is not a keyword');
    if (tokenAt(tokens, index + 1) !== '(') throw new StepError(bytesRepr(keyword) + ' is not followed by parameters');
    const found = parameters(tokens, index + 2, 1);
    return [keyword.toUpperCase(), found[0], found[1]];
  }

  /** The keyword and the parameters of one statement, with its id and its semicolon taken off. */
  function parseStatement(body) {
    const tokens = tokensOf(body);
    let keyword;
    let params;
    let index;
    try {
      if (tokenAt(tokens, 0) !== '(') {
        [keyword, params, index] = keywordAndParameters(tokens, 0);
      } else {
        params = [];
        const names = [];
        index = 1;
        while (tokenAt(tokens, index) !== ')') {
          const found = keywordAndParameters(tokens, index);
          names.push(found[0]);
          params.push(new Typed(found[0], found[1]));
          index = found[2];
        }
        index += 1;
        keyword = '(' + names.join(' ') + ')';
      }
    } catch (error) {
      if (error === ENDS_EARLY) throw new StepError('a statement ends too early');
      throw error;
    }
    if (index !== tokens.length) throw new StepError('a statement goes on after its parameters');
    return [keyword, params];
  }

  /** A value with references and order as they stand. Two values with the same text are the same value. */
  function exactText(value) {
    if (typeof value === 'string') return value;
    if (typeof value === 'number') return '#' + value;
    if (Array.isArray(value)) return '(' + value.map(exactText).join(',') + ')';
    return value.k + '(' + value.p.map(exactText).join(',') + ')';
  }

  function realText(x) {
    if (x === Infinity) return '1.E+999';
    if (x === -Infinity) return '-1.E+999';
    const repr = floatRepr(x);
    const at = repr.indexOf('e');
    let mantissa = at < 0 ? repr : repr.slice(0, at);
    const exponent = at < 0 ? '' : repr.slice(at + 1);
    if (mantissa.indexOf('.') < 0) mantissa += '.';
    else if (mantissa.endsWith('.0')) mantissa = mantissa.slice(0, -1);
    return exponent ? mantissa + 'E' + exponent : mantissa;
  }

  function escapedString(points) {
    let out = '';
    let run = [];
    const flush = function () {
      if (!run.length) return;
      const wide = run.some(function (c) { return c > 0xffff; });
      out += wide ? '\\X4\\' : '\\X2\\';
      for (const c of run) out += c.toString(16).toUpperCase().padStart(wide ? 8 : 4, '0');
      out += '\\X0\\';
      run = [];
    };
    for (const c of points) {
      if (c < 0x20 || c > 0x7e) { run.push(c); continue; }
      flush();
      if (c === 0x27) out += "''";
      else if (c === 0x5c) out += '\\\\';
      else out += String.fromCharCode(c);
    }
    flush();
    return out;
  }

  /** A value as an exchange file writes it. */
  function valueText(value) {
    if (typeof value === 'number') return '#' + value;
    if (Array.isArray(value)) return '(' + value.map(valueText).join(',') + ')';
    if (value instanceof Typed) return value.k + '(' + value.p.map(valueText).join(',') + ')';
    const first = value[0];
    if (first === 'r') return realText(floatFromHex(value.slice(1)));
    if (first === 'i') return value.slice(1);
    if (first === 's') return "'" + escapedString(codePointsOfUtf8(atomContent(value))) + "'";
    if (first === 'x') return "'" + atomContent(value).split("'").join("''") + "'";
    return value;
  }

  /** A keyword and its parameters as a file writes them; a complex instance has no commas between its parts. */
  function statementText(keyword, params) {
    if (keyword[0] === '(') return '(' + params.map(valueText).join('') + ')';
    return keyword + '(' + params.map(valueText).join(',') + ')';
  }

  function schemaName(params) {
    const names = params.length ? params[0] : null;
    if (Array.isArray(names) && names.length === 1 && typeof names[0] === 'string' && names[0][0] === 's') {
      return stringOfAtom(names[0]).text;
    }
    throw new StepError('FILE_SCHEMA does not name one schema');
  }

  /** One exchange structure: where each instance stands in the bytes, parsed when it is asked for. */
  class StepFile {
    constructor(data) {
      this.data = data;
      this.header = new Map();
      this.headerValues = [];
      this.schema = '';
      this.ids = [];
      this.starts = [];
      this.ends = [];
      this.places = new Map();
      this.byId = null;
      this.keywordTable = null;
      this.scan();
    }

    get length() { return this.ids.length; }

    line(position) {
      let count = 1;
      for (let at = this.data.indexOf('\n'); at >= 0 && at < position; at = this.data.indexOf('\n', at + 1)) count++;
      return count;
    }

    statement(position) {
      const found = statementAt(this.data, position);
      if (found === null) throw new StepError('line ' + this.line(position) + ' starts no statement');
      return found;
    }

    word(position, word) {
      const found = this.statement(position);
      const body = strip(this.data.slice(found.start, found.end));
      if (body !== word) throw new StepError(word + ' is what should come here, not ' + bytesRepr(body.slice(0, 40)));
      return found.stop;
    }

    scan() {
      const data = this.data;
      let position = data.slice(0, 3) === BYTE_ORDER_MARK ? 3 : 0;
      position = this.word(position, 'ISO-10303-21');
      position = this.word(position, 'HEADER');
      for (;;) {
        const found = this.statement(position);
        position = found.stop;
        const body = data.slice(found.start, found.end);
        if (strip(body) === 'ENDSEC') break;
        const [keyword, params] = parseStatement(body);
        this.header.set(keyword, params.map(exactText).join(','));
        this.headerValues.push([keyword, params]);
        if (keyword === 'FILE_SCHEMA') this.schema = schemaName(params);
      }
      position = this.word(position, 'DATA');
      let last = -1;
      let ascending = true;
      for (;;) {
        const found = this.statement(position);
        const before = position;
        position = found.stop;
        if (found.id === null) {
          if (strip(data.slice(found.start, found.end)) !== 'ENDSEC') {
            throw new StepError('line ' + this.line(before) + ' is not an instance');
          }
          break;
        }
        const id = instanceId(found.id);
        if (id > last) last = id;
        else if (ascending) {
          if (id === last) throw new StepError('instance #' + id + ' is defined twice');
          ascending = false;
        }
        this.ids.push(id);
        this.starts.push(found.start);
        this.ends.push(found.end);
      }
      this.word(position, 'END-ISO-10303-21');
      let twice = -1;
      for (let place = 0; place < this.ids.length; place++) {
        const id = this.ids[place];
        if (this.places.has(id)) { if (twice < 0) twice = place; } else this.places.set(id, place);
      }
      if (twice >= 0) throw new StepError('instance #' + this.ids[twice] + ' is defined twice');
      if (!ascending) {
        this.byId = this.ids.map(function (_id, place) { return place; });
        const ids = this.ids;
        this.byId.sort(function (a, b) { return ids[a] - ids[b]; });
      }
    }

    /** Where the instance with this id stands, or -1. */
    place(id) {
      if (typeof id !== 'number') return -1;
      const found = this.places.get(id);
      return found === undefined ? -1 : found;
    }

    has(id) { return this.place(id) >= 0; }

    /** [keyword, parameters] of the instance with this id. */
    get(id) {
      const place = this.place(id);
      if (place < 0) throw new Error('no instance #' + id);
      const found = this.at(place);
      return [found[1], found[2]];
    }

    /** [id, keyword, parameters] of the instance at a place. */
    at(place) {
      const [keyword, params] = parseStatement(this.data.slice(this.starts[place], this.ends[place]));
      return [this.ids[place], keyword, params];
    }

    placesById() {
      if (this.byId !== null) return this.byId;
      const out = new Array(this.ids.length);
      for (let i = 0; i < out.length; i++) out[i] = i;
      return out;
    }

    keywordAt(place) {
      KEYWORD_AT.lastIndex = this.starts[place];
      const found = KEYWORD_AT.exec(this.data);
      if (found && KEYWORD_AT.lastIndex <= this.ends[place]) return found[1].toUpperCase();
      return this.at(place)[1];
    }

    keywordOf(id) { return this.keywordAt(this.place(id)); }

    /** The keywords once each, and for each place the index of its keyword among them. */
    keywords() {
      if (this.keywordTable === null) {
        const names = [];
        const index = new Map();
        const codes = new Array(this.ids.length);
        for (let place = 0; place < this.ids.length; place++) {
          const keyword = this.keywordAt(place);
          let code = index.get(keyword);
          if (code === undefined) {
            code = names.length;
            index.set(keyword, code);
            names.push(keyword);
          }
          codes[place] = code;
        }
        this.keywordTable = [names, codes];
      }
      return this.keywordTable;
    }

    idsOf(keyword) {
      const [names, codes] = this.keywords();
      const code = names.indexOf(keyword);
      const out = [];
      if (code < 0) return out;
      for (let place = 0; place < codes.length; place++) if (codes[place] === code) out.push(this.ids[place]);
      return out;
    }

    /** How the instance is written, for a report. */
    textOf(id, limit) {
      limit = limit || 200;
      const place = this.place(id);
      const start = this.starts[place];
      const end = this.ends[place];
      const text = this.data.slice(start, Math.min(end, start + limit)).replace(/[\x80-\xff]/g, '\ufffd');
      return end - start > limit ? '#' + id + '=' + text + '\u2026' : '#' + id + '=' + text;
    }

    /** How many bytes above 0x7F the file holds. */
    rawBytes() {
      const found = this.data.match(/[\x80-\xff]/g);
      return found ? found.length : 0;
    }
  }

  /** The instances in a run of `#id=...;` lines: [id, statement]. */
  function statementsOf(text) {
    const out = [];
    let position = 0;
    while (position < text.length) {
      const found = statementAt(text, position);
      if (found === null || found.id === null) throw new StepError('a block of instances holds something else');
      out.push([Number(found.id), text.slice(position, found.stop).replace(/^[\x09-\x0d\x20]+/, '')]);
      position = found.stop;
      if (text[position] === '\n') position += 1;
    }
    return out;
  }

  // ---- the schema (ifc_db.schema) ---------------------------------------------------------------------------------------

  const CAMEL_BOUNDARY = /(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])/g;
  const IDENTIFIER = /^[A-Za-z_][A-Za-z0-9_]*$/;

  function safeIdentifier(name) {
    if (!IDENTIFIER.test(name)) throw new Error('unsafe identifier from converter: ' + strRepr(name));
    return name;
  }

  /** The relationship type for an IFC attribute: IsDefinedBy becomes IS_DEFINED_BY. */
  function relationshipType(attribute) {
    return safeIdentifier(safeIdentifier(attribute).replace(CAMEL_BOUNDARY, '_').toUpperCase());
  }

  function shapeOf(text) {
    const parts = text.split(' ');
    return [parts.slice(0, -1), parts[parts.length - 1]];
  }

  const SCHEMAS = new Map();

  class Schema {
    constructor(name) {
      const tables = loadTables();
      if (!tables) throw new Error('ifc-db-tables.js is not loaded');
      const table = tables.schemas[String(name).toUpperCase()];
      if (!table) throw new StepError('IfcOpenShell knows no schema named ' + strRepr(String(name).slice(0, 40)));
      this.name = String(name).toUpperCase();
      this.entities = new Map();
      for (const key of Object.keys(table.entities)) this.entities.set(key.toUpperCase(), [key, table.entities[key]]);
      this.types = new Map();
      for (const key of Object.keys(table.types)) this.types.set(key.toUpperCase(), shapeOf(table.types[key]));
      this.attributeCache = new Map();
      this.chainCache = new Map();
      this.inverseCache = new Map();
    }

    static of(name) {
      const key = String(name).toUpperCase();
      if (!SCHEMAS.has(key)) SCHEMAS.set(key, new Schema(name));
      return SCHEMAS.get(key);
    }

    allAttributes(keyword) {
      const entry = this.entities.get(keyword);
      if (!entry) return null;
      const above = entry[1][0] ? this.allAttributes(entry[1][0].toUpperCase()) : [];
      return above.concat(entry[1][1]);
    }

    /** The attributes of a class by position, or null for what is no class of this schema. */
    attributes(keyword) {
      if (!this.attributeCache.has(keyword)) {
        const all = this.allAttributes(keyword);
        let out = null;
        if (all) {
          const derived = new Set(this.entities.get(keyword)[1][2]);
          out = all.map(function (attribute, position) {
            const [kinds, leaf] = shapeOf(attribute[1]);
            return { name: attribute[0], kinds: kinds, leaf: leaf, derived: derived.has(position),
              relationship: relationshipType(attribute[0]), points: attribute[2] || 0 };
          });
        }
        this.attributeCache.set(keyword, out);
      }
      return this.attributeCache.get(keyword);
    }

    /** [aggregates, leaf] of a typed value such as IFCLABEL, or null. */
    definedType(keyword) {
      return this.types.get(keyword) || null;
    }

    /** The class and its supertypes, nearest first, by the schema's names; empty for what is no class. */
    chain(keyword) {
      let found = this.chainCache.get(keyword);
      if (!found) {
        found = [];
        let entry = this.entities.get(keyword);
        while (entry) {
          found.push(entry[0]);
          entry = entry[1][0] ? this.entities.get(entry[1][0].toUpperCase()) : null;
        }
        this.chainCache.set(keyword, found);
      }
      return found;
    }

    allInverses(keyword) {
      const entry = this.entities.get(keyword);
      if (!entry) return [];
      const above = entry[1][0] ? this.allInverses(entry[1][0].toUpperCase()) : [];
      return above.concat(entry[1][3]);
    }

    /** What refers back to a class, by the attribute that does the referring. */
    inverses(keyword) {
      let found = this.inverseCache.get(keyword);
      if (!found) {
        found = new Map();
        for (const [name, attribute, source] of this.allInverses(keyword)) {
          if (!found.has(attribute)) found.set(attribute, []);
          found.get(attribute).push({ name: name, attribute: attribute, source: source.toUpperCase() });
        }
        this.inverseCache.set(keyword, found);
      }
      return found;
    }

    /** The inverse attributes of `target` that an instance of `source` shows up in through `attribute`. */
    refersBack(source, attribute, target) {
      const inverses = this.inverses(target).get(attribute);
      if (!inverses || !inverses.length) return [];
      const ancestors = new Set(this.chain(source).map(function (name) { return name.toUpperCase(); }));
      return inverses.filter(function (inverse) { return ancestors.has(inverse.source); }).map(function (inverse) { return inverse.name; });
    }
  }

  // ---- values between STEP and nodes (ifc_db.lossless) ------------------------------------------------------------------

  const TYPE_SUFFIX = '__type';
  const STEP_SUFFIX = '__step';
  const TAGGED = '$json';
  const ALL_ARGUMENTS = 'ifc_args';
  const ARGUMENT_RELATIONSHIP = 'ARGUMENT';
  const POINTS = '$points';
  const ROWS = '$rows';
  const NOT_NATURAL = {};

  function isReference(value) { return typeof value === 'number'; }

  function naturalAtom(atom, leaf) {
    if (typeof atom !== 'string') throw NOT_NATURAL;
    const first = atom[0];
    if (first === 'r') {
      const number = floatFromHex(atom.slice(1));
      if (Number.isFinite(number)) return new PyFloat(number);
    } else if (first === 'i') {
      const integer = BigInt(atom.slice(1));
      if (integer >= -MAX_INT64 && integer < MAX_INT64) return intValue(integer);
    } else if (first === 's') {
      if (leaf === 'string') {
        const found = stringOfAtom(atom);
        if (!found.unstorable) return found.text;
      }
    } else if (first === '.') {
      if (leaf === 'enumeration') return atom.slice(1, -1);
      if ((leaf === 'logical' || leaf === 'boolean') && (atom === '.T.' || atom === '.F.')) return atom === '.T.';
      if (leaf === 'logical' && atom === '.U.') return 'UNKNOWN';
    } else if (first === '"' && leaf === 'binary') return atom.slice(1, -1);
    throw NOT_NATURAL;
  }

  function atomOf(value, leaf) {
    if (typeof value === 'boolean') return value ? '.T.' : '.F.';
    if (typeof value === 'number' || typeof value === 'bigint') return 'i' + value.toString();
    if (value instanceof PyFloat) return 'r' + floatHex(value.value);
    if (typeof value === 'string') {
      if (leaf === 'string') return stringAtom(value);
      if (leaf === 'enumeration') return '.' + value + '.';
      if (leaf === 'logical' && value === 'UNKNOWN') return '.U.';
      if (leaf === 'binary') return '"' + value + '"';
    }
    throw NOT_NATURAL;
  }

  /** Rows of `size` REALs, 2 or 3, as a list of points; null for any other list of lists. */
  function asPoints(rows, size) {
    if ((size !== 2 && size !== 3) || !rows.length) return null;
    if (!rows.every(function (row) { return Array.isArray(row) && row.length === size; })) return null;
    if (!rows.every(function (row) { return row.every(function (item) { return item instanceof PyFloat; }); })) return null;
    return { [POINTS]: rows };
  }

  function natural(value, kinds, leaf, known, points) {
    if (isReference(value)) {
      if (kinds.length || !known(value)) throw NOT_NATURAL;
      return [null, [[0, value]]];
    }
    if (!Array.isArray(value)) {
      if (kinds.length) throw NOT_NATURAL;
      return [naturalAtom(value, leaf), []];
    }
    if (!kinds.length) throw NOT_NATURAL;
    if (!value.length) return [[], []];
    if (kinds.length === 1) {
      if (value.every(isReference)) {
        if (!value.every(known)) throw NOT_NATURAL;
        return [null, value.map(function (target, i) { return [i, target]; })];
      }
      const items = value.map(function (item) { return naturalAtom(item, leaf); });
      if (new Set(items.map(pyType)).size !== 1) throw NOT_NATURAL;
      return [items, []];
    }
    if (kinds.length !== 2 || !value.every(function (row) { return Array.isArray(row) && row.length; })) throw NOT_NATURAL;
    if (value.every(function (row) { return row.every(isReference); })) {
      if (!value.every(function (row) { return row.every(known); })) throw NOT_NATURAL;
      const found = [];
      value.forEach(function (row, r) { row.forEach(function (target, c) { found.push([[r, c], target]); }); });
      return [null, found];
    }
    const rows = value.map(function (row) { return row.map(function (item) { return naturalAtom(item, leaf); }); });
    const marked = asPoints(rows, points);
    return [marked !== null ? marked : { [ROWS]: rows }, []];
  }

  function comparePositions(a, b) {
    if (typeof a === 'number') return a - b;
    return a[0] !== b[0] ? a[0] - b[0] : a[1] - b[1];
  }

  function fromNatural(prop, references, kinds, leaf) {
    if (references.length) {
      const ordered = references.slice().sort(function (x, y) { return comparePositions(x[0], y[0]); });
      if (!kinds.length) {
        if (ordered.length !== 1) throw NOT_NATURAL;
        return ordered[0][1];
      }
      if (kinds.length === 1) return ordered.map(function (reference) { return reference[1]; });
      const rows = [];
      let current = null;
      for (const [[row], target] of ordered) {
        if (row !== current) { rows.push([]); current = row; }
        rows[rows.length - 1].push(target);
      }
      return rows;
    }
    if (!kinds.length) return atomOf(prop, leaf);
    let rows = null;
    if (prop !== null && typeof prop === 'object' && !Array.isArray(prop) && POINTS in prop) rows = prop[POINTS];
    else if (prop !== null && typeof prop === 'object' && !Array.isArray(prop) && ROWS in prop) rows = prop[ROWS];
    else if (Array.isArray(prop) && kinds.length === 2) rows = prop;
    if (rows !== null) return rows.map(function (row) { return row.map(function (item) { return atomOf(item, leaf); }); });
    if (Array.isArray(prop)) return prop.map(function (item) { return atomOf(item, leaf); });
    throw NOT_NATURAL;
  }

  /** Python's == between two values of the reader. */
  function sameValue(a, b) {
    if (Array.isArray(a)) {
      if (!Array.isArray(b) || a.length !== b.length) return false;
      for (let i = 0; i < a.length; i++) if (!sameValue(a[i], b[i])) return false;
      return true;
    }
    if (a instanceof Typed) return b instanceof Typed && a.k === b.k && sameValue(a.p, b.p);
    return a === b;
  }

  function tagged(value, known, references) {
    if (isReference(value)) {
      if (!known(value)) return { d: value };
      references.push([references.length, value]);
      return { r: references.length - 1 };
    }
    if (Array.isArray(value)) return value.map(function (item) { return tagged(item, known, references); });
    if (value instanceof Typed) return { t: value.k, v: value.p.map(function (item) { return tagged(item, known, references); }) };
    const first = value[0];
    if (value === '$') return null;
    if (value === '*') return { a: '*' };
    if (first === 'r') {
      const number = floatFromHex(value.slice(1));
      return Number.isFinite(number) ? new PyFloat(number) : { f: value.slice(1) };
    }
    if (first === 'i') return intValue(BigInt(value.slice(1)));
    if (first === 's') return stringOfAtom(value).text;
    if (first === 'x') return { x: atomContent(value) };
    if (first === '.') return { e: value.slice(1, -1) };
    return { b: value.slice(1, -1) };
  }

  function idsOutsideTheNodes(value, kinds, known) {
    if (isReference(value)) return !kinds.length && !known(value) ? value : null;
    if (Array.isArray(value) && value.length && kinds.length === 1) {
      if (value.every(function (item) { return isReference(item) && !known(item); })) return value;
    }
    return null;
  }

  function encodeNatural(value, attribute, schema, known) {
    let kinds = attribute.kinds;
    let leaf = attribute.leaf;
    let points = attribute.points;
    let typeName = null;
    let inner = value;
    if (value instanceof Typed) {
      const shape = schema.definedType(value.k);
      if (shape === null || value.p.length !== 1) throw NOT_NATURAL;
      [kinds, leaf] = shape;
      points = 0;
      typeName = value.k;
      inner = value.p[0];
    }
    const [prop, references] = natural(inner, kinds, leaf, known, points);
    if (!sameValue(fromNatural(prop, references, kinds, leaf), inner)) throw NOT_NATURAL;
    return [prop, typeName, references];
  }

  const NOTHING = function () { return false; };

  /** A file's header as JSON text. It has no references. */
  function encodeHeader(header) {
    return dumps(header.map(function (entry) {
      return [entry[0], entry[1].map(function (value) { return tagged(value, NOTHING, []); })];
    }));
  }

  /** The properties of an instance, and its references as [attribute name, position, target]. */
  function encodeInstance(keyword, params, schema, known) {
    const attributes = schema.attributes(keyword);
    const properties = {};
    const references = [];
    if (attributes === null || attributes.length !== params.length) {
      const found = [];
      properties[ALL_ARGUMENTS] = dumps(params.map(function (value) { return tagged(value, known, found); }));
      for (const [position, target] of found) references.push([ARGUMENT_RELATIONSHIP, position, target]);
      return [properties, references];
    }
    attributes.forEach(function (attribute, index) {
      const value = params[index];
      if (value === (attribute.derived ? '*' : '$')) return;
      const name = attribute.name;
      const outside = idsOutsideTheNodes(value, attribute.kinds, known);
      if (outside !== null) {
        properties[name + STEP_SUFFIX] = outside;
        return;
      }
      let found;
      try {
        const [prop, typeName, refs] = encodeNatural(value, attribute, schema, known);
        found = refs;
        if (prop !== null) properties[name] = prop;
        if (typeName !== null) properties[name + TYPE_SUFFIX] = typeName;
      } catch (error) {
        if (error !== NOT_NATURAL) throw error;
        found = [];
        properties[name] = dumps(tagged(value, known, found));
        properties[name + TYPE_SUFFIX] = TAGGED;
      }
      for (const [position, target] of found) references.push([name, position, target]);
    });
    return [properties, references];
  }

  // ---- storey heights (ifc_db.convert.storey_heights) --------------------------------------------------------------------

  const PREFIX = {
    '.EXA.': 1e18, '.PETA.': 1e15, '.TERA.': 1e12, '.GIGA.': 1e9, '.MEGA.': 1e6, '.KILO.': 1e3, '.HECTO.': 1e2,
    '.DECA.': 1e1, '.DECI.': 1e-1, '.CENTI.': 1e-2, '.MILLI.': 1e-3, '.MICRO.': 1e-6, '.NANO.': 1e-9,
    '.PICO.': 1e-12, '.FEMTO.': 1e-15, '.ATTO.': 1e-18,
  };

  function real(value) {
    if (value instanceof Typed && value.p.length === 1) value = value.p[0];
    if (typeof value === 'string' && value[0] === 'r') return floatFromHex(value.slice(1));
    if (typeof value === 'string' && value[0] === 'i') return Number(BigInt(value.slice(1)));
    return null;
  }

  function unit(vector) {
    const head = vector.slice(0, 3);
    const length = Math.sqrt(pySum(head.map(function (item) { return item * item; })));
    return length > 1e-12 ? head.map(function (item) { return item / length; }) : null;
  }

  function zipStrict(a, b) {
    if (a.length !== b.length) throw new Error('zip() arguments have different lengths');
    return a.map(function (item, i) { return [item, b[i]]; });
  }

  function times(a, b) {
    const out = [];
    for (let row = 0; row < 3; row++) {
      const line = [];
      for (let column = 0; column < 4; column++) {
        line.push(pySum([0, 1, 2].map(function (k) { return a[row][k] * b[k][column]; })) + (column === 3 ? a[row][3] : 0.0));
      }
      out.push(line);
    }
    return out;
  }

  /** For each IfcBuildingStorey, elevation_m and elevation_source, as convert.storey_heights gives them. */
  function storeyHeights(file, schema) {
    const named = function (step) {
      if (typeof step !== 'number' || !file.has(step)) return {};
      const [keyword, params] = file.get(step);
      const attributes = schema.attributes(keyword) || [];
      if (attributes.length !== params.length) return {};
      const out = {};
      attributes.forEach(function (attribute, i) { out[attribute.name] = params[i]; });
      return out;
    };
    const keyword = function (step) { return typeof step === 'number' && file.has(step) ? file.keywordOf(step) : ''; };
    const metres = function (unitStep, depth) {
      const found = named(unitStep);
      if (depth > 8 || !Object.keys(found).length) return null;
      if (keyword(unitStep) === 'IFCSIUNIT') {
        if (found.Name !== '.METRE.') return null;
        return typeof found.Prefix === 'string' && Object.prototype.hasOwnProperty.call(PREFIX, found.Prefix) ? PREFIX[found.Prefix] : 1.0;
      }
      const measure = named(found.ConversionFactor);
      const value = real(measure.ValueComponent);
      const inner = metres(measure.UnitComponent, depth + 1);
      return value !== null && inner !== null ? value * inner : null;
    };
    const numbers = function (step, name) {
      const list = named(step)[name];
      const found = Array.isArray(list) ? list.map(real) : [];
      return found.length && found.indexOf(null) < 0 ? found : null;
    };
    const axes = function (step) {
      const found = named(step);
      let origin = keyword(found.Location) === 'IFCCARTESIANPOINT' ? numbers(found.Location, 'Coordinates') : null;
      if (origin === null || (keyword(step) !== 'IFCAXIS2PLACEMENT3D' && keyword(step) !== 'IFCAXIS2PLACEMENT2D')) return null;
      origin = origin.concat([0.0, 0.0]).slice(0, 3);
      const z = unit((numbers(found.Axis, 'DirectionRatios') || [0.0, 0.0, 1.0]).concat([0.0]));
      let x = unit((numbers(found.RefDirection, 'DirectionRatios') || [1.0, 0.0, 0.0]).concat([0.0]));
      if (z === null || x === null) return null;
      const along = pySum(zipStrict(x, z).map(function (pair) { return pair[0] * pair[1]; }));
      x = unit(zipStrict(x, z).map(function (pair) { return pair[0] - along * pair[1]; }));
      if (x === null) return null;
      if (z.length < 3 || x.length < 3) throw new Error('tuple index out of range');
      const y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]];
      return [0, 1, 2].map(function (row) { return [x[row], y[row], z[row], origin[row]]; });
    };
    const placed = function (step, seen) {
      const found = named(step);
      if (keyword(step) !== 'IFCLOCALPLACEMENT' || seen.has(step) || seen.size > 64) return null;
      const local = axes(found.RelativePlacement);
      const parent = found.PlacementRelTo;
      if (local === null || typeof parent !== 'number') return local;
      const above = placed(parent, new Set(seen).add(step));
      return above !== null ? times(above, local) : null;
    };
    const heights = new Map();
    const projects = file.idsOf('IFCPROJECT');
    const units = projects.length === 1 ? named(named(projects[0]).UnitsInContext).Units : null;
    const lengths = Array.isArray(units) ? units.filter(function (u) { return named(u).UnitType === '.LENGTHUNIT.'; }) : [];
    const scale = lengths.length === 1 ? metres(lengths[0], 0) : null;
    if (scale === null) return heights;
    for (const step of file.idsOf('IFCBUILDINGSTOREY')) {
      const storey = named(step);
      const elevation = real(storey.Elevation);
      if (elevation !== null) {
        heights.set(step, { elevation_m: new PyFloat(elevation * scale), elevation_source: 'attribute' });
        continue;
      }
      const matrix = placed(storey.ObjectPlacement, new Set());
      if (matrix !== null) heights.set(step, { elevation_m: new PyFloat(matrix[2][3] * scale), elevation_source: 'placement' });
    }
    return heights;
  }

  // ---- the conversion (ifc_db.convert.convert_lossless) ------------------------------------------------------------------

  const GEOMETRY_ROOTS = [
    'IfcRepresentationItem', 'IfcRepresentation', 'IfcProductRepresentation', 'IfcRepresentationContext', 'IfcProfileDef',
    'IfcPresentationStyle', 'IfcPresentationStyleAssignment', 'IfcPresentationLayerAssignment', 'IfcObjectPlacement',
    'IfcPlacement', 'IfcPresentationItem',
  ];
  const BULK_GEOMETRY = [
    'IfcPoint', 'IfcDirection', 'IfcVector', 'IfcCartesianPointList', 'IfcTessellatedItem', 'IfcTopologicalRepresentationItem',
    'IfcCurve', 'IfcColourRgbList', 'IfcTextureVertexList', 'IfcTextureCoordinate', 'IfcIndexedColourMap',
  ];
  const BLOCK_BYTES = 256 * 1024;
  const FORM_VERSION = 2;

  function formOf(options) {
    if (options.includeGeometry && options.geometryInBlocks) throw new Error('geometry is either nodes or in blocks, not both');
    if (options.form) {
      if (['skeleton', 'nodes', 'blocks'].indexOf(options.form) < 0) throw new Error('no form named ' + options.form);
      return options.form;
    }
    return options.includeGeometry ? 'nodes' : options.geometryInBlocks ? 'blocks' : 'skeleton';
  }

  /**
   * The records of convert_lossless, in its order: a node record per instance that is a node ({t: 'n', step, labels,
   * props}), a record per block of instances kept as STEP text ({t: 'g', first, instances, statements}, and `text` when
   * `options.encodeBlock` deflates and encodes the statements as Python does), the header ({t: 'h', ...}), and a record
   * per reference ({t: 'e', a, b, type, position}) and per inverse one ({t: 'e', a, b, type}). REALs are PyFloat.
   *
   * options: form ('skeleton', the default, 'nodes' or 'blocks'; or includeGeometry / geometryInBlocks as in Python),
   * maxEntities (5000000), encodeBlock (a function from the statements, a binary string, to the block's text).
   */
  function records(input, options) {
    options = options || {};
    const form = formOf(options);
    const maxEntities = options.maxEntities === undefined ? 5000000 : options.maxEntities;
    const data = binaryOf(input);
    let file;
    let schema;
    let heights;
    let names;
    let codes;
    let project;
    let projectHistory = null;
    try {
      file = new StepFile(data);
      if (file.length > maxEntities) throw new ConversionError('the model has more than ' + maxEntities + ' entities');
      schema = Schema.of(file.schema);
      heights = storeyHeights(file, schema);
      [names, codes] = file.keywords();
      project = file.idsOf('IFCPROJECT')[0];
      if (project !== undefined) {
        const params = file.get(project)[1];
        const value = params.length > 1 ? params[1] : null;
        projectHistory = typeof value === 'number' ? value : null;
      }
    } catch (error) {
      if (error instanceof StepError) throw new ConversionError(error.message);
      throw error;
    }
    const roots = new Set(form === 'blocks' ? GEOMETRY_ROOTS : BULK_GEOMETRY);
    const geometry = names.map(function (name) { return form !== 'nodes' && schema.chain(name).some(function (c) { return roots.has(c); }); });
    const history = names.map(function (name) { return schema.chain(name).indexOf('IfcOwnerHistory') >= 0; });
    const historyPlace = file.place(projectHistory);
    const inBlock = function (place) {
      const code = codes[place];
      return form !== 'nodes' && (geometry[code] || (history[code] && place !== historyPlace));
    };
    const kept = names.map(function (_name, code) { return !geometry[code] && !history[code]; });
    const targetsWith = function (also) {
      return function (step) {
        const place = file.place(step);
        return place >= 0 && (kept[codes[place]] || place === also);
      };
    };
    const targets = targetsWith(-1);
    const nodeHistory = historyPlace >= 0 && !geometry[codes[historyPlace]];
    const projectTargets = targetsWith(nodeHistory ? historyPlace : -1);
    const summary = { entities: 0, relationships: 0, skipped: 0, ifc_project_guid: null, classes: {} };
    const nodes = [];
    const forward = [];
    const backward = [];
    const back = new Map();
    let blocks;
    try {
      for (let place = 0; place < codes.length; place++) {
        const code = codes[place];
        if (inBlock(place)) { summary.skipped += 1; continue; }
        const [step, keyword, params] = file.at(place);
        const known = step === project ? projectTargets : targets;
        const [properties, found] = encodeInstance(keyword, params, schema, known);
        const chain = schema.chain(keyword);
        const className = chain.length ? chain[0] : keyword;
        const fromHere = new Map();
        for (const [attribute, position, target] of found) {
          forward.push({ t: 'e', a: step, b: target, type: attribute, position: position });
          const targetCode = codes[file.place(target)];
          const pair = code + ' ' + attribute + ' ' + targetCode;
          if (!back.has(pair)) back.set(pair, schema.refersBack(names[code], attribute, names[targetCode]));
          for (const inverse of back.get(pair)) {
            const key = target + ' ' + inverse;
            if (!fromHere.has(key)) fromHere.set(key, [target, inverse]);
          }
        }
        for (const [target, inverse] of fromHere.values()) backward.push({ t: 'e', a: target, b: step, type: inverse });
        summary.relationships += found.length + fromHere.size;
        summary.entities += 1;
        summary.classes[className] = (summary.classes[className] || 0) + 1;
        if (step === project) summary.ifc_project_guid = properties.GlobalId === undefined ? null : properties.GlobalId;
        nodes.push({
          t: 'n', step: step, labels: chain.filter(function (name) { return IDENTIFIER.test(name); }),
          props: Object.assign({ ifc_class: className }, properties, heights.get(step) || {}),
        });
      }
      blocks = blocksOf(file, inBlock, options.encodeBlock);
    } catch (error) {
      if (error instanceof StepError) throw new ConversionError(error.message);
      throw error;
    }
    const header = {
      t: 'h', schema: file.schema, entities: summary.entities, relationships: summary.relationships, skipped: summary.skipped,
      ifc_project_guid: summary.ifc_project_guid, classes: summary.classes, lossless: true, geometry: form,
      ifc_header: encodeHeader(file.headerValues),
    };
    return nodes.concat(blocks, [header], forward, backward);
  }

  function blocksOf(file, inBlock, encode) {
    const out = [];
    let lines = [];
    let size = 0;
    let first = 0;
    const block = function () {
      const statements = lines.join('');
      const record = { t: 'g', first: first, instances: lines.length };
      if (encode) record.text = encode(statements);
      record.statements = statements;
      return record;
    };
    for (const place of file.placesById()) {
      if (!inBlock(place)) continue;
      const [step, keyword, params] = file.at(place);
      const line = '#' + step + '=' + statementText(keyword, params) + ';\n';
      if (!lines.length) first = step;
      lines.push(line);
      size += line.length;
      if (size >= BLOCK_BYTES) {
        out.push(block());
        lines = [];
        size = 0;
      }
    }
    if (lines.length) out.push(block());
    return out;
  }

  // ---- the graph the importer makes (ifc_db.records, ifc_db.importer, the Cypher backend) ---------------------------------

  /** A value with its REALs as numbers, and whether it held any. */
  function plain(value, found) {
    if (value instanceof PyFloat) { found.float = true; return value.value; }
    if (Array.isArray(value)) return value.map(function (item) { return plain(item, found); });
    return value;
  }

  /**
   * The graph that importing a file gives, as IFC-DB's importer writes it to Neo4j or Memgraph:
   * {model, nodes: [{id, labels, props, floats?}], edges: [{source, target, type, props}], blocks: [{id, first_step,
   * instances, statements, text?}]}. Every node has the labels Entity and its class with its supertypes, and the
   * properties id (`<model>:<STEP id>`), step_id and model_id beside its values. A list of points is a list of rows of
   * coordinates, as the database gives it back, and any other nested list JSON text. A reference is an edge named after
   * its attribute in UPPER_SNAKE with its `position`, an inverse attribute an edge the other way without one.
   * JavaScript has one kind of number, so `floats` names the properties that hold REALs; with `options.exact` the REALs
   * stay PyFloat instead. options: modelId ('model') and those of `records`.
   */
  function graph(input, options) {
    options = options || {};
    const modelId = String(options.modelId === undefined ? 'model' : options.modelId);
    const all = Array.isArray(input) ? input : records(input, options);
    const out = { model: null, nodes: [], edges: [], blocks: [] };
    let header = {};
    for (const record of all) {
      if (record.t === 'n') {
        const props = {};
        const points = {};
        for (const key of Object.keys(record.props)) {
          const value = record.props[key];
          const marked = value !== null && typeof value === 'object' && !Array.isArray(value) && !(value instanceof PyFloat);
          if (marked && POINTS in value) points[key] = value[POINTS];
          else if (marked && ROWS in value) props[key] = dumps(value[ROWS]);
          else props[key] = value;
        }
        props.id = modelId + ':' + record.step;
        props.step_id = record.step;
        props.model_id = modelId;
        Object.assign(props, points);
        const node = { id: props.id, labels: ['Entity'].concat(record.labels), props: props };
        if (!options.exact) {
          const floats = [];
          for (const key of Object.keys(props)) {
            const found = { float: false };
            props[key] = plain(props[key], found);
            if (found.float) floats.push(key);
          }
          if (floats.length) node.floats = floats;
        }
        out.nodes.push(node);
      } else if (record.t === 'g') {
        const block = { id: modelId + ':' + record.first, first_step: record.first, instances: record.instances };
        if (record.text !== undefined) block.text = record.text;
        block.statements = record.statements;
        out.blocks.push(block);
      } else if (record.t === 'h') {
        header = record;
      } else if (record.t === 'e') {
        out.edges.push({
          source: modelId + ':' + record.a, target: modelId + ':' + record.b, type: relationshipType(record.type),
          props: record.position === undefined ? {} : { position: record.position },
        });
      }
    }
    const facts = {
      id: modelId, format: 'step', form_version: FORM_VERSION, schema: header.schema, ifc_project_guid: header.ifc_project_guid,
      entities: out.nodes.length, relationships: out.edges.length, skipped: header.skipped === undefined ? 0 : header.skipped,
      lossless: header.lossless === undefined ? false : header.lossless, geometry: header.geometry, ifc_header: header.ifc_header,
    };
    out.model = {};
    for (const key of Object.keys(facts)) if (facts[key] !== null && facts[key] !== undefined) out.model[key] = facts[key];
    return out;
  }

  // ---- paths from a GlobalId (ifc_db.paths) ------------------------------------------------------------------------------

  const MAX_STEPS = 32;
  const STEP_PATTERN = /^([A-Za-z][A-Za-z0-9_]*)((?:\[\p{Nd}+\])*)\n?$/u;
  const INDEX = /\[(\p{Nd}+)\]/gu;
  const LITERAL_FIRST = /^[A-Z_]/;
  const CONTENT_DEPTH = 3;
  const NAMES = {};
  ['ActionID', 'AssetID', 'CO2Content', 'COContent', 'DeltaTY', 'DeltaTZ', 'DeltaT_Y', 'DeltaT_Z', 'MomentOfInertiaYZ', 'PHLevel',
    'PermitID', 'ProcedureID', 'RequestID', 'RotationalDisplacementRX', 'RotationalDisplacementRY', 'RotationalDisplacementRZ',
    'SourceCRS', 'TargetCRS'].forEach(function (name) { NAMES[relationshipType(name)] = name; });
  const FROM_BLOCK = {
    StyledByItem: ['IfcStyledItem', 'Item'],
    LayerAssignment: ['IfcPresentationLayerAssignment', 'AssignedItems'],
    LayerAssignments: ['IfcPresentationLayerAssignment', 'AssignedItems'],
    HasColours: ['IfcIndexedColourMap', 'MappedTo'],
    HasTextures: ['IfcIndexedTextureMap', 'MappedTo'],
    ToFaceSet: ['IfcPolygonalFaceSet', 'Faces'],
    HasTextureMaps: ['IfcTextureMap', 'MappedTo'],
    HasTexCoords: ['IfcTextureCoordinateIndices', 'TexCoordsOf'],
    AnnotatedSurface: ['IfcAnnotationSurface', 'TextureCoordinates'],
  };
  const STANDING = new Set(Object.values(FROM_BLOCK).map(function (pair) { return pair[0]; }));
  const FROM_BLOCK_PAIRS = (function () {
    const seen = new Map();
    for (const pair of Object.values(FROM_BLOCK)) seen.set(pair[0] + ' ' + pair[1], pair);
    return Array.from(seen.values()).sort(function (a, b) { return compareStrings(a[0], b[0]) || compareStrings(a[1], b[1]); });
  })();

  function digitValue(text) {
    let total = 0n;
    for (const ch of text) {
      let c = ch.codePointAt(0);
      let zero = c;
      while (/\p{Nd}/u.test(String.fromCodePoint(zero - 1))) zero -= 1;
      c = (c - zero) % 10;
      total = total * 10n + BigInt(c);
    }
    return intValue(total);
  }

  function inverseName(label, attribute, schemaName) {
    const names = Object.keys(FROM_BLOCK).filter(function (name) { return FROM_BLOCK[name][0] === label && FROM_BLOCK[name][1] === attribute; });
    if (names.length > 1) return schemaName.toUpperCase().startsWith('IFC2X3') ? 'LayerAssignments' : 'LayerAssignment';
    return names.length ? names[0] : null;
  }

  function stepText(name, positions) {
    return name + positions.map(function (p) { return '[' + p + ']'; }).join('');
  }

  /** The steps of a path: [{name, positions}]. */
  function parsePath(path) {
    if (path === '') return [];
    const steps = path.split('.').map(function (text) {
      const found = STEP_PATTERN.exec(text);
      if (!found) throw new PathError(strRepr(text) + ' is not an attribute name with positions');
      const positions = [];
      for (const index of found[2].matchAll(INDEX)) positions.push(digitValue(index[1]));
      return { name: found[1], positions: positions };
    });
    if (steps.length > MAX_STEPS) throw new PathError('the path has more than ' + MAX_STEPS + ' steps');
    return steps;
  }

  /** The IFC attribute name a relationship type was made from. */
  function attributeName(type) {
    if (Object.prototype.hasOwnProperty.call(NAMES, type)) return NAMES[type];
    return type.split('_').map(function (part) { return part.slice(0, 1).toUpperCase() + part.slice(1).toLowerCase(); }).join('');
  }

  function positionOf(value) {
    if (value === null || value === undefined) return [];
    return Array.isArray(value) ? value.map(Number) : [Number(value)];
  }

  function compareTuples(a, b) {
    const n = Math.min(a.length, b.length);
    for (let i = 0; i < n; i++) if (a[i] !== b[i]) return a[i] < b[i] ? -1 : 1;
    return a.length - b.length;
  }

  function stepsOf(value) {
    if (Array.isArray(value)) return value.filter(function (v) { return typeof v === 'number'; });
    return typeof value === 'number' ? [value] : [];
  }

  /** The graph as the searches read it: heads, references both ways, and content in the form Python dumps it. */
  class Index {
    constructor(found) {
      this.graph = found;
      this.modelId = found.model.id;
      this.schema = found.model.schema || '';
      this.nodes = new Map();
      this.out = new Map();
      this.in = new Map();
      for (const node of found.nodes) {
        const props = node.props;
        const floats = new Set(node.floats || []);
        this.nodes.set(props.step_id, {
          step: props.step_id, ifcClass: props.ifc_class === undefined ? null : props.ifc_class, labels: new Set(node.labels),
          globalId: props.GlobalId === undefined ? null : props.GlobalId, props: props, floats: floats,
        });
        this.out.set(props.step_id, []);
        this.in.set(props.step_id, []);
      }
      const stepOf = function (id) { return Number(id.slice(id.lastIndexOf(':') + 1)); };
      for (const edge of found.edges) {
        const reference = { a: stepOf(edge.source), type: edge.type, b: stepOf(edge.target),
          position: edge.props.position === undefined ? null : edge.props.position };
        if (!this.nodes.has(reference.a) || !this.nodes.has(reference.b)) continue;
        this.out.get(reference.a).push(reference);
        this.in.get(reference.b).push(reference);
      }
      this.keys = new Map();
      this.orders = new Map();
      this.kept = new Map();
    }

    head(step) { return this.nodes.get(step) || null; }

    exact(node, key) {
      const value = node.props[key];
      if (!node.floats.has(key)) return value;
      const wrap = function (item) { return Array.isArray(item) ? item.map(wrap) : typeof item === 'number' ? new PyFloat(item) : item; };
      return wrap(value);
    }

    content(step, depth, seen) {
      const node = this.nodes.get(step);
      if (!node) return null;
      const literal = {};
      for (const key of Object.keys(node.props)) {
        if (LITERAL_FIRST.test(key) && !key.endsWith(STEP_SUFFIX)) literal[key] = this.exact(node, key);
      }
      const out = [literal];
      if (depth > 0 && !seen.has(step)) {
        const references = this.out.get(step).filter(function (r) { return r.position !== null; }).slice();
        references.sort(function (x, y) { return compareStrings(x.type, y.type) || compareTuples(positionOf(x.position), positionOf(y.position)); });
        const further = new Set(seen).add(step);
        for (const reference of references) {
          out.push([reference.type, positionOf(reference.position), this.content(reference.b, depth - 1, further)]);
        }
      }
      return out;
    }

    /** Steps in the order of their content, so that the order owes nothing to STEP ids. */
    order(steps) {
      for (const step of steps) {
        if (!this.keys.has(step)) this.keys.set(step, dumps(this.content(step, CONTENT_DEPTH, new Set()), true));
      }
      const modelId = this.modelId;
      const keys = this.keys;
      return steps.slice().sort(function (a, b) {
        return compareStrings(keys.get(a), keys.get(b)) || compareStrings(modelId + ':' + a, modelId + ':' + b) || a - b;
      });
    }

    intoBlocks(label) {
      const key = label === null ? '' : label;
      if (!this.kept.has(key)) {
        const found = [];
        for (const node of this.nodes.values()) {
          if (label !== null && !node.labels.has(label)) continue;
          const kept = {};
          let any = false;
          for (const name of Object.keys(node.props)) if (name.endsWith(STEP_SUFFIX)) { kept[name] = node.props[name]; any = true; }
          if (any) found.push([node, kept]);
        }
        this.kept.set(key, found);
      }
      return this.kept.get(key);
    }

    referringFromBlock(blockStep, name) {
      const [label, attribute] = FROM_BLOCK[name];
      const found = [];
      for (const [node, kept] of this.intoBlocks(label)) {
        const refs = kept[attribute + STEP_SUFFIX];
        if (refs === blockStep || (Array.isArray(refs) && refs.indexOf(blockStep) >= 0)) found.push(node);
      }
      return found;
    }

    /** Where `target` stands among the members of an inverse set, by content. */
    positionIn(group, target) {
      const key = group.join(' ');
      if (!this.orders.has(key)) {
        const [inBlock, step, name] = group;
        const members = inBlock
          ? this.referringFromBlock(step, name).map(function (node) { return node.step; })
          : this.out.get(step).filter(function (r) { return r.type === name; }).map(function (r) { return r.b; });
        this.orders.set(key, this.order(members));
      }
      return [this.orders.get(key).indexOf(target)];
    }
  }

  const INDEXES = new WeakMap();

  function indexOf(found) {
    if (found instanceof Index) return found;
    if (!INDEXES.has(found)) INDEXES.set(found, new Index(found));
    return INDEXES.get(found);
  }

  function member(index, members, wanted, step, where) {
    const ordered = index.order(members.map(function (node) { return node.step; }));
    if (wanted.length !== 1 || wanted[0] >= ordered.length) {
      throw new PathError(where + ': ' + step.name + ' has ' + ordered.length + ' members, no position ' + listText(wanted));
    }
    return members.find(function (node) { return node.step === ordered[wanted[0]]; });
  }

  function listText(values) { return '[' + values.join(', ') + ']'; }

  /**
   * The node that `path` from the instance `globalId` leads to, as {id, step, ifc_class}, or {step, in_block: true} for
   * an instance kept in a block. Anything else is a PathError. `found` is what `graph` gives.
   */
  function resolve(found, globalId, path) {
    const steps = parsePath(path);
    const index = indexOf(found);
    const starts = Array.from(index.nodes.values()).filter(function (node) { return node.globalId === globalId; });
    if (!starts.length) throw new PathError('no instance of the model has the GlobalId ' + strRepr(globalId));
    if (starts.length > 1) throw new PathError(starts.length + ' instances of the model have the GlobalId ' + strRepr(globalId));
    let current = starts[0];
    steps.forEach(function (step, i) {
      const where = 'step ' + (i + 1) + ', ' + stepText(step.name, step.positions);
      if (typeof current === 'number') {
        if (!Object.prototype.hasOwnProperty.call(FROM_BLOCK, step.name)) {
          throw new PathError(where + ': #' + current + ' is kept in a block, and a path goes on from it only backwards');
        }
        const members = index.referringFromBlock(current, step.name);
        if (!members.length) throw new PathError(where + ': #' + current + ', kept in a block, has no ' + step.name);
        current = member(index, members, step.positions.length ? step.positions : [0], step, where);
        return;
      }
      const node = current;
      const type = relationshipType(step.name);
      const rows = index.out.get(node.step).filter(function (r) { return r.type === type; });
      const wanted = step.positions.length ? step.positions : [0];
      if (rows.length && rows.every(function (r) { return r.position === null; })) {
        current = member(index, rows.map(function (r) { return index.head(r.b); }), wanted, step, where);
        return;
      }
      const at = rows.filter(function (r) { return compareTuples(positionOf(r.position), wanted) === 0 && r.position !== null; });
      if (at.length === 1) {
        current = index.head(at[0].b);
        return;
      }
      let kept = node.props[step.name + STEP_SUFFIX];
      if (kept === undefined || kept === null) {
        if (rows.length) throw new PathError(where + ': ' + step.name + ' has no position ' + listText(wanted));
        throw new PathError(where + ': ' + node.ifcClass + ' has no reference ' + step.name);
      }
      const positions = step.positions.length ? step.positions : Array.isArray(kept) ? [0] : [];
      for (const position of positions) {
        if (!Array.isArray(kept) || position >= kept.length) throw new PathError(where + ': ' + step.name + ' has no position ' + listText(positions));
        kept = kept[position];
      }
      if (typeof kept !== 'number') throw new PathError(where + ': ' + step.name + ' has no position ' + listText(positions));
      current = kept;
    });
    if (typeof current === 'number') return { step: current, in_block: true };
    return { id: index.modelId + ':' + current.step, step: current.step, ifc_class: current.ifcClass };
  }

  /** The position of an inverse step, ordered when it is compared. */
  class Position {
    constructor(index, group, target) { this.index = index; this.group = group; this.target = target; }
    value() { return this.index.positionIn(this.group, this.target); }
  }

  function compareElements(a, b) {
    if (a instanceof Position) a = a.value();
    if (b instanceof Position) b = b.value();
    if (Array.isArray(a)) return compareTuples(a, b);
    if (typeof a === 'string') return compareStrings(a, b);
    return a < b ? -1 : a > b ? 1 : 0;
  }

  function compareKeys(a, b) {
    const n = Math.min(a.length, b.length);
    for (let i = 0; i < n; i++) {
      const order = compareElements(a[i], b[i]);
      if (order) return order;
    }
    return a.length - b.length;
  }

  function itemKey(item) { return (item[0] ? 'b' : 'n') + item[1]; }

  function referrers(index, frontier) {
    const found = [];
    const steps = frontier.filter(function (item) { return !item[0]; }).map(function (item) { return item[1]; });
    const blocks = new Set(frontier.filter(function (item) { return item[0]; }).map(function (item) { return item[1]; }));
    if (steps.length) {
      for (const step of steps) {
        for (const reference of index.in.get(step) || []) {
          const inverse = reference.position === null;
          const positions = inverse ? new Position(index, [false, reference.a, reference.type], reference.b) : positionOf(reference.position);
          found.push([[false, reference.a], index.head(reference.a).globalId, inverse, attributeName(reference.type), positions, [false, reference.b]]);
        }
      }
      for (const step of steps) {
        const node = index.head(step);
        if (!node || !Array.from(node.labels).some(function (label) { return STANDING.has(label); })) continue;
        for (const [label, attribute] of FROM_BLOCK_PAIRS) {
          const name = inverseName(label, attribute, index.schema);
          const refs = node.props[attribute + STEP_SUFFIX];
          if (!node.labels.has(label) || name === null || refs === undefined || refs === null) continue;
          for (const blockStep of Array.isArray(refs) ? refs : [refs]) {
            found.push([[true, blockStep], null, true, name, new Position(index, [true, blockStep, name], node.step), [false, node.step]]);
          }
        }
      }
    }
    if (blocks.size) {
      for (const [node, kept] of index.intoBlocks(null)) {
        for (const key of Object.keys(kept)) {
          const name = key.slice(0, -STEP_SUFFIX.length);
          const value = kept[key];
          const listed = Array.isArray(value) ? value.map(function (v, i) { return [i, v]; }) : [[null, value]];
          for (const [position, blockStep] of listed) {
            if (blocks.has(blockStep)) {
              found.push([[false, node.step], node.globalId, false, name, position === null ? [] : [position], [true, blockStep]]);
            }
          }
        }
      }
    }
    return found;
  }

  function level(found, best) {
    let rooted = null;
    const onward = new Map();
    for (const [source, globalId, inverse, name, positions, item] of found) {
      const [tailKey, tail] = best.get(itemKey(item));
      const key = [inverse ? 1 : 0, name, positions].concat(tailKey);
      const plainForward = !inverse && Array.isArray(positions) && positions.length === 1 && positions[0] === 0;
      const written = plainForward ? [] : positions;
      const path = [[name, written]].concat(tail);
      if (globalId !== null) {
        if (rooted === null || compareKeys(key, rooted[0]) < 0 || (compareKeys(key, rooted[0]) === 0 && compareStrings(globalId, rooted[1]) < 0)) {
          rooted = [key, globalId, path];
        }
      } else {
        const id = itemKey(source);
        if (!best.has(id) && (!onward.has(id) || compareKeys(key, onward.get(id)[1][0]) < 0)) onward.set(id, [source, [key, path]]);
      }
    }
    return [rooted, onward];
  }

  function writtenPath(path) {
    return path.map(function (entry) {
      const positions = entry[1] instanceof Position ? entry[1].value() : entry[1];
      return stepText(entry[0], positions);
    }).join('.');
  }

  /**
   * The path the instance `step` is named by, {global_id, path}: the shortest from an instance with a GlobalId, forward
   * steps before inverse ones, the attribute names in alphabetical order, the lowest position and the lowest GlobalId.
   * A PathError when no GlobalId reaches it.
   */
  function canonicalPath(found, step) {
    const index = indexOf(found);
    const node = index.head(step);
    if (node && node.globalId !== null) return { global_id: node.globalId, path: '' };
    const start = [!node, step];
    const best = new Map([[itemKey(start), [[], []]]]);
    let frontier = [start];
    for (let i = 0; i < MAX_STEPS; i++) {
      const [rooted, onward] = level(referrers(index, frontier), best);
      if (rooted !== null) return { global_id: rooted[1], path: writtenPath(rooted[2]) };
      if (!onward.size) break;
      frontier = [];
      for (const [id, [source, entry]] of onward) {
        best.set(id, entry);
        frontier.push(source);
      }
    }
    if (!node) throw new PathError('the model has no node #' + step + ', and no GlobalId reaches it through a block');
    throw new PathError('no GlobalId reaches #' + step + '; only its STEP id names it');
  }

  /** The nodes that no GlobalId reaches, forward or backward, as [{step, ifc_class}] by STEP id. */
  function unreachable(found) {
    const index = indexOf(found);
    const out = new Map();
    for (const [a, references] of index.out) out.set(a, new Set(references.map(function (r) { return r.b; })));
    const intoBlocks = new Map();
    const standing = new Map();
    for (const [node, kept] of index.intoBlocks(null)) {
      for (const value of Object.values(kept)) {
        if (!intoBlocks.has(node.step)) intoBlocks.set(node.step, new Set());
        for (const s of stepsOf(value)) intoBlocks.get(node.step).add(s);
      }
      for (const [label, attribute] of FROM_BLOCK_PAIRS) {
        if (!node.labels.has(label)) continue;
        for (const blockStep of stepsOf(kept[attribute + STEP_SUFFIX])) {
          if (!standing.has(blockStep)) standing.set(blockStep, new Set());
          standing.get(blockStep).add(node.step);
        }
      }
    }
    const fromBlocks = new Set();
    for (const block of index.graph.blocks) {
      for (const [, statement] of statementsOf(block.statements)) {
        const text = statement.slice(statement.indexOf('=') + 1);
        for (const match of text.matchAll(/#(\d+)/g)) fromBlocks.add(Number(match[1]));
      }
    }
    const reached = new Set();
    for (const node of index.nodes.values()) if (node.globalId !== null || fromBlocks.has(node.step)) reached.add(node.step);
    let frontier = Array.from(reached);
    while (frontier.length) {
      const next = new Set();
      for (const step of frontier) {
        for (const b of out.get(step) || []) next.add(b);
        for (const blockStep of intoBlocks.get(step) || []) {
          for (const s of standing.get(blockStep) || []) next.add(s);
          if (index.nodes.has(blockStep)) next.add(blockStep);
        }
      }
      frontier = Array.from(next).filter(function (s) { return !reached.has(s); });
      for (const s of frontier) reached.add(s);
    }
    return Array.from(index.nodes.values()).filter(function (node) { return !reached.has(node.step); })
      .map(function (node) { return { step: node.step, ifc_class: node.ifcClass }; })
      .sort(function (a, b) { return a.step - b.step; });
  }

  // ---- the same model? (ifc_db.equivalence) ------------------------------------------------------------------------------

  const MAX_FAILED_PAIRINGS = 10000;
  const MAX_EXPANDED_VALUES = 1000000;
  const UNORDERED = new Set(['set', 'bag']);
  const NOTHING_THERE = '#?';
  const MAX_SHOWN = 5;
  const GEOREFERENCE = {
    IFCMAPCONVERSION: null, IFCMAPCONVERSIONSCALED: null, IFCRIGIDOPERATION: null, IFCPROJECTEDCRS: null, IFCGEOGRAPHICCRS: null,
    IFCGEOMETRICREPRESENTATIONCONTEXT: null, IFCGEOMETRICREPRESENTATIONSUBCONTEXT: null,
    IFCSITE: ['ObjectPlacement', 'RefLatitude', 'RefLongitude', 'RefElevation', 'SiteAddress'],
    IFCPROJECT: ['UnitsInContext'],
  };
  const GEOREFERENCE_PROPERTY_SETS = new Set(['s19:ePSet_MapConversion', 's18:ePSet_ProjectedCRS']);

  function kindsOfType(schema, keyword) {
    const shape = schema.definedType(keyword);
    return shape ? shape[0] : [];
  }

  function check(name, passed, detail) { return { name: name, passed: passed, detail: detail || '' }; }

  /** The instances of two files as one graph, split into classes until each holds one instance from either file. */
  class Matching {
    constructor(first, second, schema) {
      this.files = [first, second];
      this.schema = schema;
      this.split = first.length;
      this.ids = first.ids.concat(second.ids);
      const size = this.ids.length;
      this.ordered = new Array(size).fill(null).map(function () { return []; });
      this.unordered = new Array(size).fill(null).map(function () { return []; });
      this.incoming = new Array(size).fill(null).map(function () { return []; });
      this.skeleton = new Array(size).fill(0);
      this.members = [];
      this.balance = [];
      this.tied = new Set();
      this.log = [];
      const skeletons = new Map();
      this.compile(first, 0, skeletons);
      this.compile(second, this.split, skeletons);
      this.colour = this.skeleton.slice();
      for (let i = 0; i < skeletons.size; i++) { this.members.push(new Set()); this.balance.push(0); }
      this.colour.forEach((cls, node) => {
        this.members[cls].add(node);
        this.balance[cls] += node < this.split ? 1 : -1;
      });
      for (let cls = 0; cls < this.members.length; cls++) this.noteTie(cls);
    }

    compile(file, base, skeletons) {
      const nodes = new Map();
      file.ids.forEach(function (id, offset) { nodes.set(id, base + offset); });
      for (let place = 0; place < file.length; place++) {
        const [id, keyword, params] = file.at(place);
        const node = nodes.get(id);
        const ordered = [];
        const groups = [];
        const attributes = this.schema.attributes(keyword) || [];
        const parts = [keyword];
        params.forEach((value, position) => {
          if (typeof value === 'string') parts.push(value);
          else parts.push(this.fold(value, position < attributes.length ? attributes[position].kinds : [], nodes, ordered, groups));
        });
        const text = parts.join('|');
        if (!skeletons.has(text)) skeletons.set(text, skeletons.size);
        this.skeleton[node] = skeletons.get(text);
        this.ordered[node] = ordered;
        this.unordered[node] = groups;
        ordered.forEach((target, slot) => { this.incoming[target].push([slot * 2, node]); });
        groups.forEach((group, slot) => { for (const target of group) this.incoming[target].push([slot * 2 + 1, node]); });
      }
    }

    fold(value, kinds, nodes, ordered, groups) {
      if (typeof value === 'string') return value;
      if (typeof value === 'number') {
        const node = nodes.get(value);
        if (node === undefined) return NOTHING_THERE;
        ordered.push(node);
        return '#';
      }
      if (value instanceof Typed) {
        const inner = kindsOfType(this.schema, value.k);
        return value.k + '(' + value.p.map((item) => this.fold(item, inner, nodes, ordered, groups)).join(',') + ')';
      }
      const rest = kinds.slice(1);
      if (kinds.length && UNORDERED.has(kinds[0])) {
        const parts = this.foldUnordered(value, rest, nodes, groups);
        if (parts !== null) return '(' + parts.join(',') + ')';
      }
      return '(' + value.map((item) => this.fold(item, rest, nodes, ordered, groups)).join(',') + ')';
    }

    foldUnordered(value, kinds, nodes, groups) {
      const parts = [];
      const members = [];
      for (const item of value) {
        if (typeof item === 'number') {
          const node = nodes.get(item);
          if (node === undefined) parts.push(NOTHING_THERE);
          else { members.push(node); parts.push('#'); }
          continue;
        }
        const inside = [];
        const nested = [];
        const part = this.fold(item, kinds, nodes, inside, nested);
        if (inside.length || nested.length) return null;
        parts.push(part);
      }
      parts.sort(compareBinary);
      if (members.length) groups.push(members);
      return parts;
    }

    noteTie(cls) {
      if (this.members[cls].size > 2) this.tied.add(cls);
      else this.tied.delete(cls);
    }

    splitOff(cls, nodes) {
      const fresh = this.members.length;
      const moved = new Set(nodes);
      this.members.push(moved);
      let delta = 0;
      for (const node of nodes) {
        this.members[cls].delete(node);
        this.colour[node] = fresh;
        delta += node < this.split ? 1 : -1;
      }
      this.balance.push(delta);
      this.balance[cls] -= delta;
      this.log.push([cls, fresh]);
      this.noteTie(cls);
      this.noteTie(fresh);
      return fresh;
    }

    undo(mark) {
      while (this.log.length > mark) {
        const [cls, fresh] = this.log.pop();
        const moved = this.members.pop();
        this.balance[cls] += this.balance.pop();
        for (const node of moved) { this.members[cls].add(node); this.colour[node] = cls; }
        this.tied.delete(fresh);
        this.noteTie(cls);
      }
    }

    signature(node) {
      const colour = this.colour;
      const ordered = this.ordered[node].map(function (target) { return colour[target]; });
      const groups = this.unordered[node].map(function (group) { return group.map(function (t) { return colour[t]; }).sort(function (a, b) { return a - b; }); });
      const incoming = this.incoming[node].map(function (edge) { return [edge[0], colour[edge[1]]]; })
        .sort(function (a, b) { return a[0] - b[0] || a[1] - b[1]; });
      return JSON.stringify([ordered, groups, incoming]);
    }

    neighbours(node) {
      const out = this.ordered[node].slice();
      for (const group of this.unordered[node]) out.push.apply(out, group);
      for (const edge of this.incoming[node]) out.push(edge[1]);
      return out;
    }

    /** Split classes until they are stable. Returns a class that lost its balance, or null. */
    refine(dirty) {
      let pending = new Set(dirty);
      while (pending.size) {
        const touched = new Map();
        for (const node of pending) {
          const cls = this.colour[node];
          if (!touched.has(cls)) touched.set(cls, []);
          touched.get(cls).push(node);
        }
        pending = new Set();
        for (const [cls, nodes] of touched) {
          const parts = new Map();
          for (const node of nodes) {
            const key = this.signature(node);
            if (!parts.has(key)) parts.set(key, []);
            parts.get(key).push(node);
          }
          const moving = Array.from(parts.values());
          if (nodes.length === this.members[cls].size) {
            let largest = 0;
            for (let i = 1; i < moving.length; i++) if (moving[i].length > moving[largest].length) largest = i;
            moving.splice(largest, 1);
          }
          for (const part of moving) {
            const fresh = this.splitOff(cls, part);
            if (this.balance[fresh]) return fresh;
            for (const node of part) for (const n of this.neighbours(node)) pending.add(n);
          }
        }
      }
      return null;
    }

    /** Settle the classes that are still tied: true, false when no pairing exists, null at the limit. */
    search() {
      let failures = 0;
      const frames = [];
      while (this.tied.size) {
        const cls = this.tied.values().next().value;
        let node = null;
        for (const m of this.members[cls]) if (m < this.split && (node === null || m < node)) node = m;
        frames.push([cls, node, new Set(), this.log.length]);
        let settled = false;
        while (frames.length) {
          const [frameClass, frameNode, tried, mark] = frames[frames.length - 1];
          this.undo(mark);
          let partner = null;
          for (const other of this.members[frameClass]) {
            if (other >= this.split && !tried.has(other) && (partner === null || other < partner)) partner = other;
          }
          if (partner === null) { frames.pop(); continue; }
          tried.add(partner);
          this.splitOff(frameClass, [frameNode, partner]);
          const dirty = this.neighbours(frameNode).concat(this.neighbours(partner));
          if (this.refine(dirty) === null) { settled = true; break; }
          failures += 1;
          if (failures > MAX_FAILED_PAIRINGS) return null;
        }
        if (!settled) return false;
      }
      return true;
    }

    pairing() {
      const pairs = new Map();
      for (const members of this.members) {
        if (members.size) {
          const [one, other] = Array.from(members).sort(function (a, b) { return a - b; });
          pairs.set(one, other);
        }
      }
      return pairs;
    }

    firstWrong(pairs) {
      const sameList = function (a, b) { return a.length === b.length && a.every(function (x, i) { return x === b[i]; }); };
      const sorted = function (list) { return list.slice().sort(function (a, b) { return a - b; }); };
      for (const [one, other] of pairs) {
        if (this.skeleton[one] !== this.skeleton[other] || !sameList(this.ordered[one].map(function (t) { return pairs.get(t); }), this.ordered[other])) return one;
        const ours = this.unordered[one];
        const theirs = this.unordered[other];
        if (ours.length !== theirs.length) throw new Error('zip() arguments have different lengths');
        for (let i = 0; i < ours.length; i++) {
          if (!sameList(sorted(ours[i].map(function (t) { return pairs.get(t); })), sorted(theirs[i]))) return one;
        }
      }
      return null;
    }

    withoutPartner(cls, how) {
      const inFirst = this.balance[cls] > 0;
      let node = null;
      for (const m of this.members[cls]) if ((m < this.split) === inFirst && (node === null || m < node)) node = m;
      const here = inFirst ? 'first' : 'second';
      const there = inFirst ? 'second' : 'first';
      const written = this.files[inFirst ? 0 : 1].textOf(this.ids[node]);
      return 'No instance in the ' + there + ' file ' + how + ' ' + written + ' in the ' + here + '.';
    }
  }

  function sameModel(first, second) {
    const name = 'same_model';
    if (first.schema !== second.schema) return check(name, false, 'The schemas differ: ' + first.schema + ' and ' + second.schema + '.');
    if (first.length !== second.length) return check(name, false, 'The files have ' + first.length + ' and ' + second.length + ' instances.');
    const matching = new Matching(first, second, Schema.of(first.schema));
    for (let cls = 0; cls < matching.balance.length; cls++) {
      if (matching.balance[cls]) return check(name, false, matching.withoutPartner(cls, 'has the values of'));
    }
    const lost = matching.refine(matching.ids.map(function (_id, node) { return node; }));
    if (lost !== null) return check(name, false, matching.withoutPartner(lost, 'has the place in the model of'));
    matching.log = [];
    const settled = matching.search();
    if (settled === null) return check(name, null, 'No answer after ' + MAX_FAILED_PAIRINGS + ' tries at pairing instances that look alike.');
    if (!settled) return check(name, false, 'No pairing exists, though every instance has others that look alike.');
    const wrong = matching.firstWrong(matching.pairing());
    if (wrong !== null) return check(name, null, 'The pairing found does not hold at #' + matching.ids[wrong] + ' in the first file.');
    return check(name, true, first.length + ' instances are paired one to one, and every pair was checked.');
  }

  function digests(file) {
    const texts = new Map();
    const classes = new Map();
    const named = new Map();
    for (let place = 0; place < file.length; place++) {
      const [id, keyword, params] = file.at(place);
      texts.set(id, [keyword].concat(params.map(exactText)).join('|'));
      classes.set(keyword, (classes.get(keyword) || 0) + 1);
      const isPropertySet = keyword === 'IFCPROPERTYSET' && params.length > 2 && typeof params[2] === 'string' && GEOREFERENCE_PROPERTY_SETS.has(params[2]);
      if (Object.prototype.hasOwnProperty.call(GEOREFERENCE, keyword) || isPropertySet) {
        if (!named.has(keyword)) named.set(keyword, []);
        named.get(keyword).push(id);
      }
    }
    return [texts, classes, named];
  }

  function unionSorted(a, b) {
    return Array.from(new Set(Array.from(a).concat(Array.from(b)))).sort(compareBinary);
  }

  function checkHeader(first, second) {
    const differing = unionSorted(first.header.keys(), second.header.keys())
      .filter(function (key) { return first.header.get(key) !== second.header.get(key); });
    if (differing.length) return check('header', false, 'These differ: ' + differing.join(', ') + '.');
    return check('header', true);
  }

  function checkClasses(first, second) {
    const count = function (map, key) { return map.get(key) || 0; };
    const differing = unionSorted(first.keys(), second.keys()).filter(function (key) { return count(first, key) !== count(second, key); });
    if (differing.length) {
      const shown = differing.slice(0, MAX_SHOWN).map(function (key) { return key + ' ' + count(first, key) + ' and ' + count(second, key); }).join(', ');
      const more = differing.length > MAX_SHOWN ? ', and ' + (differing.length - MAX_SHOWN) + ' more' : '';
      return check('classes', false, 'The number of instances per class differs: ' + shown + more + '.');
    }
    return check('classes', true);
  }

  function checkExact(first, second, ours, theirs) {
    const ids = Array.from(new Set(Array.from(ours.keys()).concat(Array.from(theirs.keys())))).sort(function (a, b) { return a - b; });
    for (const id of ids) {
      if (ours.get(id) !== theirs.get(id)) {
        if (!theirs.has(id)) return check('exact', false, 'Only the first file has ' + first.textOf(id) + '.');
        if (!ours.has(id)) return check('exact', false, 'Only the second file has ' + second.textOf(id) + '.');
        return check('exact', false, 'These differ: ' + first.textOf(id) + ' and ' + second.textOf(id) + '.');
      }
    }
    return check('exact', true);
  }

  /** Instances with their references written out as far as they lead. */
  class Expander {
    constructor(file, schema) { this.file = file; this.schema = schema; this.written = 0; }

    value(value, kinds, path) {
      if (typeof value === 'string') return value;
      if (typeof value === 'number') return this.instance(value, path);
      if (value instanceof Typed) {
        const inner = kindsOfType(this.schema, value.k);
        return value.k + '(' + value.p.map((item) => this.value(item, inner, path)).join(',') + ')';
      }
      const parts = value.map((item) => this.value(item, kinds.slice(1), path));
      if (kinds.length && UNORDERED.has(kinds[0])) parts.sort(compareBinary);
      return '(' + parts.join(',') + ')';
    }

    instance(id, path) {
      if (path.has(id)) return '#cycle';
      if (!this.file.has(id)) return NOTHING_THERE;
      const [keyword, params] = this.file.get(id);
      this.written += keyword.length + params.length;
      if (this.written > MAX_EXPANDED_VALUES) {
        throw new StepError('writing out what #' + id + ' refers to takes more than ' + MAX_EXPANDED_VALUES + ' values');
      }
      path.add(id);
      const attributes = this.schema.attributes(keyword) || [];
      const parts = params.map((item, position) => this.value(item, position < attributes.length ? attributes[position].kinds : [], path));
      path.delete(id);
      return keyword + '(' + parts.join(',') + ')';
    }

    namedAttributes(id) {
      this.written = 0;
      const [keyword, params] = this.file.get(id);
      const wanted = Object.prototype.hasOwnProperty.call(GEOREFERENCE, keyword) ? GEOREFERENCE[keyword] : null;
      const said = new Map();
      (this.schema.attributes(keyword) || []).forEach((attribute, position) => {
        if (position < params.length && (wanted === null || wanted.indexOf(attribute.name) >= 0)) {
          said.set(attribute.name, this.value(params[position], attribute.kinds, new Set([id])));
        }
      });
      return said;
    }
  }

  function readable(text) {
    const shown = text.replace(/r(-?0x[0-9a-f.]+p[+-]\d+)/g, function (_all, hex) { return floatRepr(floatFromHex(hex)); });
    return new TextDecoder('utf-8').decode(bytesOf(shown.slice(0, 120)));
  }

  function checkGeoreference(first, second, ours, theirs) {
    const name = 'georeference';
    if (first.schema !== second.schema) return check(name, null, 'The schemas differ.');
    const schema = Schema.of(first.schema);
    const expandFirst = new Expander(first, schema);
    const expandSecond = new Expander(second, schema);
    const differences = [];
    let compared = 0;
    const entryText = function (entry) {
      return JSON.stringify(Array.from(entry.entries()).sort(function (a, b) { return compareStrings(a[0], b[0]) || compareBinary(a[1], b[1]); }));
    };
    for (const keyword of unionSorted(ours.keys(), theirs.keys())) {
      const left = (ours.get(keyword) || []).map(function (id) { return expandFirst.namedAttributes(id); });
      const right = (theirs.get(keyword) || []).map(function (id) { return expandSecond.namedAttributes(id); });
      compared += left.length;
      if (left.length !== right.length) differences.push(keyword + ': ' + left.length + ' and ' + right.length + ' instances');
      else if (left.length === 1) {
        for (const [attribute, said] of left[0]) {
          if (right[0].get(attribute) !== said) {
            differences.push(keyword + '.' + attribute + ': ' + readable(said) + ' and ' + readable(right[0].has(attribute) ? right[0].get(attribute) : ''));
          }
        }
      } else {
        const a = left.map(entryText).sort();
        const b = right.map(entryText).sort();
        if (a.some(function (x, i) { return x !== b[i]; })) differences.push(keyword + ': the ' + left.length + ' instances do not say the same');
      }
    }
    if (differences.length) return check(name, false, differences.slice(0, MAX_SHOWN).join('; '));
    return check(name, true, compared + ' instances say the same.');
  }

  function answer(name, question) {
    try {
      return question();
    } catch (error) {
      if (error instanceof StepError) return check(name, null, error.message.slice(0, 300));
      if (error instanceof RangeError) return check(name, null, 'maximum recursion depth exceeded');
      throw error;
    }
  }

  function readFile(input, which) {
    try {
      const file = new StepFile(binaryOf(input));
      return [file, digests(file)];
    } catch (error) {
      if (error instanceof StepError) throw new StepError('The ' + which + ' file: ' + error.message);
      throw error;
    }
  }

  /**
   * Whether two files hold the same model, without geometry: {same_model, identical, checks: [{name, passed, detail}]},
   * as ifc_db.equivalence.compare gives it.
   */
  function compare(firstInput, secondInput) {
    let ours;
    let theirs;
    try {
      ours = readFile(firstInput, 'first');
      theirs = readFile(secondInput, 'second');
    } catch (error) {
      if (error instanceof StepError) return comparison([check('read', false, error.message)]);
      throw error;
    }
    const [first, [ourTexts, ourClasses, ourNamed]] = ours;
    const [second, [theirTexts, theirClasses, theirNamed]] = theirs;
    const raw = [['first', first], ['second', second]].filter(function (entry) { return entry[1].rawBytes(); })
      .map(function (entry) { return 'the ' + entry[0] + ' file has ' + entry[1].rawBytes(); });
    const exact = checkExact(first, second, ourTexts, theirTexts);
    return comparison([
      check('read', true, raw.length ? 'Bytes above 0x7F, which IfcOpenShell drops: ' + raw.join(', ') + '.' : ''),
      checkHeader(first, second),
      checkClasses(ourClasses, theirClasses),
      exact,
      exact.passed && first.schema === second.schema
        ? check('same_model', true, 'The instances are the same, with the same ids.')
        : answer('same_model', function () { return sameModel(first, second); }),
      answer('georeference', function () { return checkGeoreference(first, second, ourNamed, theirNamed); }),
    ]);
  }

  function comparison(checks) {
    const passed = function (name) { const found = checks.find(function (c) { return c.name === name; }); return found ? found.passed : null; };
    return { same_model: passed('same_model') === true, identical: passed('exact') === true && passed('header') === true, checks: checks };
  }

  return {
    StepError: StepError, ConversionError: ConversionError, PathError: PathError, PyFloat: PyFloat, Typed: Typed,
    FORM_VERSION: FORM_VERSION, GEOMETRY_ROOTS: GEOMETRY_ROOTS, BULK_GEOMETRY: BULK_GEOMETRY,
    records: records, graph: graph, resolve: resolve, canonicalPath: canonicalPath, unreachable: unreachable,
    parsePath: parsePath, attributeName: attributeName, relationshipType: relationshipType, compare: compare,
    dumps: dumps, StepFile: StepFile, Schema: Schema, parseStatement: parseStatement, statementText: statementText,
    statementsOf: statementsOf,
    binaryOf: binaryOf, bytesOf: bytesOf,
  };
});
