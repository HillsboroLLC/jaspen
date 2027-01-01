const fs = require('fs');
const path = require('path');

test('the collected signals retain and display the verified document filename', () => {
  const chat = fs.readFileSync(path.join(__dirname, 'JaspenChat.jsx'), 'utf8');
  expect(chat).toContain('filename: s.filename');
  expect(chat).toContain('s.filename ? `Verified · ${s.filename}` : \'Verified\'');
  expect(chat).toContain(": 'User-stated'");
});
