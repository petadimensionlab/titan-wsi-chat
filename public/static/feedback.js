(() => {
  const byId = id => document.getElementById(id);
  const dialog = byId('feedbackDialog'), form = byId('feedbackForm');
  const hint = byId('feedbackHint'), notice = byId('feedbackResult');
  const message = byId('feedbackText'), category = byId('feedbackCategory');
  const submit = byId('feedbackSave');
  byId('feedbackClose').onclick = () => dialog.close();
  byId('feedbackButton').onclick = async () => {
    dialog.showModal();
    if (submit.disabled) return;
    form.hidden = false;
    notice.textContent = '';
    hint.textContent = '通知設定を確認中…';
    submit.disabled = true;
    try {
      const response = await fetch('/api/feedback');
      if (!response.ok) throw Error();
      const config = await response.json();
      hint.textContent = config.telegram ?
        '送信すると、分類・本文・受付番号を管理者の Telegram に通知します。' :
        'Telegram 通知は未設定です。リクエストはサーバーに保存されます。';
    } catch {hint.textContent = 'Telegram 通知の設定を取得できませんでした。';}
    finally {submit.disabled = false;}
  };
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    const body = {category:category.value, message:message.value.trim()};
    if (!body.message) {notice.textContent = '本文を入力してください。'; return;}
    submit.disabled = message.disabled = category.disabled = true;
    notice.textContent = '保存中…';
    try {
      const response = await fetch('/api/feedback',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      const result = await response.json();
      if (!response.ok || !result.saved) throw new Error(result.error || '保存できませんでした。');
      const status = result.notification === 'pending' ?
        'Telegram の通知待ちに追加しました。' : 'Telegram 通知は未設定です。';
      notice.textContent = 'サーバーに保存しました。受付番号 '+result.id+'。'+status;
      form.reset();
      form.hidden = true;
    } catch (e) {notice.textContent = e instanceof SyntaxError ? '保存できませんでした。認証を確認してください。' : e.message;}
    finally {submit.disabled = message.disabled = category.disabled = false;}
  };
})();
