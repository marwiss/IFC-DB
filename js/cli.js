// This file was generated with the assistance of an AI coding tool.
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Runs the JavaScript twin for tests/test_js_twin.py: `node js/cli.js < jobs.json`. The jobs are a JSON list; each is
//   {"kind": "records", "file": path, "form": "skeleton"}                 the records, as JSON lines
//   {"kind": "graph", "file": path, "form": ..., "model": "m"}            the graph, with REALs as Python writes them
//   {"kind": "paths", "file": path, "form": ..., "model": "m", "resolve": [[global_id, path], ..]}  the path to every
//                                                                     instance, nodes and those in blocks, and more
//   {"kind": "compare", "first": path, "second": path}
// and the answer is a JSON list of results in the same order, written as Python's json.dumps writes it; a job that
// fails gives {"error": its class, "message": ...}. Blocks are deflated with Node's zlib, as Python's are.
'use strict';

const fs = require('fs');
const zlib = require('zlib');
const IfcDb = require('./ifc-db.js');

function encodeBlock(statements) {
  return zlib.deflateSync(Buffer.from(statements, 'latin1'), { level: 6 }).toString('base64');
}

function failure(error) {
  if (error instanceof IfcDb.StepError || error instanceof IfcDb.ConversionError || error instanceof IfcDb.PathError) {
    return { error: error.name, message: error.message };
  }
  return { error: 'Error', message: String(error && error.stack ? error.stack : error) };
}

function attempt(work) {
  try {
    return work();
  } catch (error) {
    return failure(error);
  }
}

function run(job) {
  if (job.kind === 'compare') return IfcDb.compare(fs.readFileSync(job.first), fs.readFileSync(job.second));
  const bytes = fs.readFileSync(job.file);
  const options = { form: job.form || 'skeleton', modelId: job.model || 'm', encodeBlock: encodeBlock, exact: true };
  if (job.kind === 'records') {
    return IfcDb.records(bytes, options).map(function (record) {
      const copy = Object.assign({}, record);
      delete copy.statements;
      return IfcDb.dumps(copy);
    });
  }
  const graph = IfcDb.graph(bytes, options);
  if (job.kind === 'graph') return graph;
  if (job.kind === 'paths') {
    const paths = {};
    const steps = graph.nodes.map(function (node) { return node.props.step_id; });
    for (const block of graph.blocks) for (const [step] of IfcDb.statementsOf(block.statements)) steps.push(step);
    for (const step of job.steps || steps) {
      paths[String(step)] = attempt(function () { return IfcDb.canonicalPath(graph, step); });
    }
    const resolved = (job.resolve || []).map(function (pair) {
      return attempt(function () { return IfcDb.resolve(graph, pair[0], pair[1]); });
    });
    return { paths: paths, unreachable: IfcDb.unreachable(graph), resolved: resolved };
  }
  throw new Error('no job of the kind ' + job.kind);
}

const jobs = JSON.parse(fs.readFileSync(0, 'utf8'));
const answers = jobs.map(function (job) { return attempt(function () { return run(job); }); });
process.stdout.write(IfcDb.dumps(answers) + '\n');
