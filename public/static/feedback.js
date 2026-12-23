(() => {
  const byId = id => document.getElementById(id);
  const dialog = byId('feedbackDialog'), form = byId('feedbackForm'), opt = byId('feedbackOpt');
  const hint = byId('feedbackHint'), draft = byId('feedbackDraft'), notice = byId('feedbackResult');
  const message = byId('feedbackText'), category = byId('feedbackCategory'), notify = byId('feedbackNotify');
  const submit = byId('feedbackSave');
  let recipient;
  byId('feedbackClose').onclick = () => dialog.close();
  byId('feedbackButton').onclick = async () => {
    dialog.showModal();
    if (submit.disabled) return;
    form.hidden = false;
    draft.hidden = opt.hidden = true;
    notice.textContent = '';
    notify.checked = false;
    recipient = null;
    hint.textContent = '通知設定を確認中…';
    submit.disabled = true;
    try {
      const response = await fetch('/api/feedback');
      if (!response.ok) throw Error();
      const config = await response.json();
      recipient = config.recipient;
      opt.hidden = !config.smtp;
      hint.textContent = config.smtp ? '通知先　'+recipient : recipient ?
        '自動メールは未設定です。保存後に '+recipient+' 宛てのメールを作成できます。' :
        'メール通知は未設定です。';
    } catch {hint.textContent = 'メール通知の設定を取得できませんでした。';}
    finally {submit.disabled = false;}
  };
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    const body = {category:category.value, message:message.value.trim(), notify:!opt.hidden && notify.checked};
    if (!body.message) {notice.textContent = '本文を入力してください。'; return;}
    const title = category.selectedOptions[0].textContent;
    submit.disabled = message.disabled = category.disabled = notify.disabled = true;
    notice.textContent = '保存中…';
    try {
      const r = await fetch('/api/feedback',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      const result = await r.json();
      if (!r.ok || !result.saved) throw new Error(result.error || '保存できませんでした。');
      notice.textContent = 'サーバーに保存しました。受付番号 '+result.id+'。'+
        (result.notified ? '通知メールを送信サーバーに渡しました。' :
          (result.notification === 'failed' ? '自動通知に失敗しました。' : 'メールは未送信です。'));
      if (!result.notified && recipient) {
        draft.href = 'mailto:'+recipient+'?subject='+encodeURIComponent('TITAN '+title+' '+result.id)+'&body='+encodeURIComponent(body.message);
        draft.hidden = false;
        notice.textContent += ' メールアプリで内容を確認し、送信してください。';
      }
      form.reset();
      form.hidden = true;
    } catch (e) {notice.textContent = e instanceof SyntaxError ? '保存できませんでした。認証を確認してください。' : e.message;}
    finally {submit.disabled = message.disabled = category.disabled = notify.disabled = false;}
  };
})();
