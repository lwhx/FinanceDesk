export interface MigrationPlan {
  trade_date: string
  versions: number[]
  confirmation: string
  retained: number[]
  target_exists: boolean
}

export interface Inspection {
  trade_date: string
  version: number
  markers: string[]
  original: string
  review?: string
}

export function reviewKey(plan: MigrationPlan, version: number) {
  return plan.confirmation + '/' + version
}

export function canReview(plan: MigrationPlan, item: Inspection) {
  return !plan.target_exists && plan.trade_date === item.trade_date &&
    plan.versions.includes(item.version) && !!item.original &&
    item.markers.some(marker => marker === 'is_test' || marker === 'market_summary.is_test') &&
    /^[a-f0-9]{64}$/.test(item.review ?? '')
}

// Keep acknowledgements scoped to this plan. Always submit in plan order,
// regardless of the order in which the administrator inspected the versions.
export function reviewProgress(plan: MigrationPlan, checked: ReadonlyMap<string, string>) {
  const reviews: string[] = []
  const missing: number[] = []
  for (const version of plan.versions) {
    const review = checked.get(reviewKey(plan, version))
    if (review) reviews.push(review)
    else missing.push(version)
  }
  return { reviews, missing, ready: !plan.target_exists && reviews.length > 0 && !missing.length }
}
