'use strict';
// Scene functions are self-contained; reject accidental undeclared identifiers.
const fs = require('fs');
const { Linter } = require('eslint');
const source = fs.readFileSync(0, 'utf8');
const linter = new Linter();
const results = linter.verify('const __scene = (' + source + ');', {
  languageOptions: {
    ecmaVersion: 2020,
    sourceType: 'script',
    globals: { Infinity: 'readonly', NaN: 'readonly', undefined: 'readonly', console: 'readonly' },
  },
  rules: { 'no-undef': 'error' },
});
process.stdout.write(JSON.stringify(results.map(x => ({line: x.line, message: x.message}))));
