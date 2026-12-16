import { Component, Suspense, type ReactNode } from "react";

type Props = { active: boolean; name: string; children: ReactNode };

export function UnavailableTab({ name }: { name: string }) {
  return <section className="panel catalog-status" role="alert">
    <h2>{name}暂时不可用</h2>
    <p>可以继续使用其他页面，或刷新网页重新加载。刷新会清除未确认的选择。</p>
    <button type="button" className="quiet" onClick={() => location.reload()}>刷新网页</button>
  </section>;
}

// Load on first visit. Keep the form or query mounted when the coach returns to BP.
export class DeferredTab extends Component<Props> {
  state = { visited: false, failed: false };

  static getDerivedStateFromProps({ active }: Props, { visited }: { visited: boolean }) {
    return active && !visited ? { visited: true } : null;
  }

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.visited) return null;
    const { active, name, children } = this.props;
    return <div hidden={!active}>
      {this.state.failed
        ? <UnavailableTab name={name}/>
        : <Suspense fallback={<section className="panel team-file-status" role="status">正在加载{name}…</section>}>
          {children}
        </Suspense>}
    </div>;
  }
}
