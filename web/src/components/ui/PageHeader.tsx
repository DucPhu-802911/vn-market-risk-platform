import React from 'react';
import { DataStatus } from '../DataStatus';

/**
 * Top of every screen. Children are extra parts beside the title (a badge); `actions` go right;
 * `crumbs` go above. Phones also show the data date here.
 */
export const PageHeader: React.FC<{
  title: string;
  crumbs?: { label: string; onClick?: () => void }[];
  actions?: React.ReactNode;
  children?: React.ReactNode;
  className?: string;
}> = ({ title, crumbs, actions, children, className = '' }) => (
  <header className={`page-header ${className}`}>
    {crumbs && (
      <nav className="crumbs" aria-label="Breadcrumb">
        {crumbs.map((c, i) => (
          <React.Fragment key={c.label}>
            {i > 0 && <span aria-hidden="true">/</span>}
            {c.onClick ? <button type="button" onClick={c.onClick}>{c.label}</button> : <span aria-current="page">{c.label}</span>}
          </React.Fragment>
        ))}
      </nav>
    )}
    <h1>{title}</h1>
    {children}
    {actions && <div className="page-header-actions">{actions}</div>}
    <DataStatus />
  </header>
);
