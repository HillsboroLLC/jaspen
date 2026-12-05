import fs from 'fs';
import path from 'path';

test('the conversation input shows the approved disclaimer', () => {
  const chat = fs.readFileSync(path.join(__dirname, 'JaspenChat.jsx'), 'utf8');
  const disclaimer = chat.match(/className="jas-chat-disclaimer"[\s\S]*?<\/div>/)?.[0];

  expect(disclaimer).toContain(
    '{" Evidence coverage doesn’t guarantee accuracy. Confidence doesn’t mean correctness. AI can make mistakes. Please review your information and results for accuracy."}',
  );
});
