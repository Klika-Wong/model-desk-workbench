import { Component, type ReactNode } from 'react';
import { uiText } from '../i18n';

export default class ScreenRecovery extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    if (this.state.failed) {
      return <section className="padded" role="alert">
        <h2>{uiText('当前界面未能加载')}</h2>
        <p>{uiText('重新载入后，可继续使用当前项目。')}</p>
        <button className="primary" onClick={() => window.location.reload()}>{uiText('重新载入界面')}</button>
      </section>;
    }
    return this.props.children;
  }
}
