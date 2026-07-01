"""
StreamFlow Churn Prediction Model
===================================
Business question: Which customers are most likely to churn,
and what are the strongest signals we should act on?

Approach: Logistic Regression + Gradient Boosted Classifier
Output:   Feature importance in business terms + churn risk segments
Scope:    DA-oriented — the deliverable is the insight, not the model
"""

import duckdb
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import seaborn as sns
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import (
    classification_report, roc_auc_score,
    ConfusionMatrixDisplay, RocCurveDisplay
)
from sklearn.pipeline import Pipeline
import warnings
warnings.filterwarnings('ignore')

# ----------------------------------------------------------------------------
# 1. LOAD DATA FROM DUCKDB
# ----------------------------------------------------------------------------

con = duckdb.connect('/dbt/streamflow.duckdb')

df = con.execute("""
    select
        customer_id,
        acquisition_channel,
        region,
        initial_tier,
        first_sub_date,
        tenure_months,
        is_churned,
        has_autopay,
        usage_last_30d,
        usage_prior_30d,
        usage_change_pct,
        failed_payment_count,
        total_tickets,
        unresolved_tickets,
        has_cancellation_request,
        is_early_tenure
    from main.dim_customers
    where tenure_months is not null
      and initial_tier != 'trial'
      and first_sub_date <= '2024-12-31'
      and (churn_date is null
           or churn_date > '2024-12-31')
""").df()

con.close()

print(f"Dataset shape: {df.shape}")
print(f"Churn rate: {df['is_churned'].mean():.1%}")
print(f"\nChurn by tier:")
print(df.groupby('initial_tier')['is_churned'].mean().round(3))
print(f"\nChurn by acquisition channel:")
print(df.groupby('acquisition_channel')['is_churned'].mean().round(3))

# ----------------------------------------------------------------------------
# 2. FEATURE ENGINEERING
# ----------------------------------------------------------------------------

# fill nulls (customers with no usage data in window)
df['usage_change_pct'] = df['usage_change_pct'].fillna(0)
df['usage_last_30d'] = df['usage_last_30d'].fillna(0)
df['usage_prior_30d'] = df['usage_prior_30d'].fillna(0)

# encode categoricals
channel_dummies = pd.get_dummies(df['acquisition_channel'], prefix='channel', drop_first=True)
tier_dummies    = pd.get_dummies(df['initial_tier'],        prefix='tier',    drop_first=True)
region_dummies  = pd.get_dummies(df['region'],              prefix='region',  drop_first=True)

feature_df = pd.concat([
    df[[
        'tenure_months',
        'has_autopay',
        'usage_last_30d',
        'usage_prior_30d',
        'usage_change_pct',
        'failed_payment_count',
        'unresolved_tickets',
        'has_cancellation_request',
        'is_early_tenure',
    ]],
    channel_dummies,
    tier_dummies,
    region_dummies,
], axis=1)

X = feature_df.astype(float)
y = df['is_churned'].astype(int)

print(f"\nFeatures used: {list(X.columns)}")

# ----------------------------------------------------------------------------
# 3. TRAIN / TEST SPLIT
# ----------------------------------------------------------------------------

X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.2, random_state=42, stratify=y
)

print(f"\nTrain size: {len(X_train)} | Test size: {len(X_test)}")

# ----------------------------------------------------------------------------
# 4. LOGISTIC REGRESSION
# keeps coefficients interpretable — every feature has a directional business story
# ----------------------------------------------------------------------------

lr_pipeline = Pipeline([
    ('scaler', StandardScaler()),
    ('model',  LogisticRegression(max_iter=1000, random_state=42, class_weight='balanced'))
])
lr_pipeline.fit(X_train, y_train)
lr_preds  = lr_pipeline.predict(X_test)
lr_proba  = lr_pipeline.predict_proba(X_test)[:, 1]
lr_auc    = roc_auc_score(y_test, lr_proba)

print("\n=== LOGISTIC REGRESSION ===")
print(f"AUC-ROC: {lr_auc:.3f}")
print(classification_report(y_test, lr_preds))

# ----------------------------------------------------------------------------
# 5. GRADIENT BOOSTED CLASSIFIER
# better accuracy; feature importances are more reliable than LR coefficients
# ----------------------------------------------------------------------------

gb_model = GradientBoostingClassifier(
    n_estimators=200, learning_rate=0.05,
    max_depth=4, random_state=42
)
gb_model.fit(X_train, y_train)
gb_preds = gb_model.predict(X_test)
gb_proba = gb_model.predict_proba(X_test)[:, 1]
gb_auc   = roc_auc_score(y_test, gb_proba)

print("\n=== GRADIENT BOOSTED CLASSIFIER ===")
print(f"AUC-ROC: {gb_auc:.3f}")
print(classification_report(y_test, gb_preds))

# ----------------------------------------------------------------------------
# 6. FEATURE IMPORTANCE — business language
# ----------------------------------------------------------------------------

importance_df = pd.DataFrame({
    'feature':    X.columns,
    'importance': gb_model.feature_importances_
}).sort_values('importance', ascending=False).head(10)

# map feature names to business-readable labels
label_map = {
    'tenure_months':             'Customer tenure (months)',
    'has_autopay':               'Autopay enabled',
    'usage_last_30d':            'Usage in last 30 days',
    'usage_prior_30d':           'Usage in prior 30 days',
    'usage_change_pct':          'Usage trend (% change)',
    'failed_payment_count':      'Failed payment count',
    'unresolved_tickets':        'Unresolved support tickets',
    'has_cancellation_request':  'Filed cancellation request',
    'is_early_tenure':           'Tenure < 3 months (early risk)',
    'channel_paid_ads':          'Acquired via paid ads',
    'channel_referral':          'Acquired via referral',
    'channel_organic_search':    'Acquired via organic search',
    'tier_pro':                  'On Pro tier',
    'tier_usage_based':          'On usage-based tier',
}
importance_df['business_label'] = importance_df['feature'].map(
    label_map).fillna(importance_df['feature'])

print("\n=== TOP CHURN PREDICTORS (business view) ===")
for _, row in importance_df.iterrows():
    bar = '█' * int(row['importance'] * 200)
    print(f"  {row['business_label']:<40} {bar} ({row['importance']:.3f})")

# ----------------------------------------------------------------------------
# 7. CHURN RISK SEGMENTATION
# score every customer, bucket into risk tiers
# this is the actual business deliverable — actionable segments
# ----------------------------------------------------------------------------

df['churn_probability'] = gb_model.predict_proba(X.astype(float))[:, 1]

df['risk_segment'] = pd.cut(
    df['churn_probability'],
    bins=[0, 0.33, 0.66, 1.0],
    labels=['Low Risk', 'Medium Risk', 'High Risk']
)

print("\n=== CHURN RISK SEGMENTS ===")
segment_summary = df.groupby('risk_segment', observed=True).agg(
    customers        = ('customer_id',      'count'),
    actual_churn_rate= ('is_churned',       'mean'),
    avg_tenure_months= ('tenure_months',    'mean'),
    avg_usage_last30d= ('usage_last_30d',   'mean'),
    pct_no_autopay   = ('has_autopay',      lambda x: 1 - x.mean()),
).round(3)
print(segment_summary)

print("\n=== BUSINESS INSIGHT SUMMARY ===")
high_risk = df[df['risk_segment'] == 'High Risk']
print(f"High-risk customers: {len(high_risk):,} ({len(high_risk)/len(df):.1%} of base)")
print(f"  → Avg tenure:       {high_risk['tenure_months'].mean():.1f} months")
print(f"  → Avg usage (30d):  {high_risk['usage_last_30d'].mean():.1f} events")
print(f"  → No autopay:       {(1 - high_risk['has_autopay'].mean()):.1%}")
print(f"  → Cancellation req: {high_risk['has_cancellation_request'].mean():.1%}")

# ----------------------------------------------------------------------------
# 8. PLOTS
# ----------------------------------------------------------------------------

fig, axes = plt.subplots(2, 2, figsize=(14, 10))
fig.suptitle('StreamFlow — Churn Prediction Analysis', fontsize=14, fontweight='bold')

# Plot 1: Feature importance
ax = axes[0, 0]
sns.barplot(data=importance_df, x='importance', y='business_label', ax=ax, palette='Blues_r')
ax.set_title('Top Churn Predictors')
ax.set_xlabel('Feature Importance')
ax.set_ylabel('')

# Plot 2: Churn probability distribution by tier
ax = axes[0, 1]
for tier in df['initial_tier'].unique():
    subset = df[df['initial_tier'] == tier]['churn_probability']
    ax.hist(subset, bins=30, alpha=0.5, label=tier, density=True)
ax.set_title('Churn Probability Distribution by Tier')
ax.set_xlabel('Predicted Churn Probability')
ax.set_ylabel('Density')
ax.legend()

# Plot 3: ROC curve comparison
ax = axes[1, 0]
RocCurveDisplay.from_predictions(y_test, lr_proba, ax=ax,
    name=f'Logistic Regression (AUC={lr_auc:.3f})')
RocCurveDisplay.from_predictions(y_test, gb_proba, ax=ax,
    name=f'Gradient Boosting (AUC={gb_auc:.3f})')
ax.set_title('ROC Curve Comparison')
ax.plot([0,1],[0,1],'k--', alpha=0.3)

# Plot 4: Risk segment breakdown
ax = axes[1, 1]
segment_counts = df['risk_segment'].value_counts()
colors = ['#2ecc71', '#f39c12', '#e74c3c']
ax.pie(segment_counts, labels=segment_counts.index, autopct='%1.1f%%',
       colors=colors, startangle=90)
ax.set_title('Customer Risk Segment Distribution')

plt.tight_layout()
plt.savefig('/dbt/churn_analysis.png', dpi=150, bbox_inches='tight')
print("\nPlot saved to /dbt/churn_analysis.png")

# ----------------------------------------------------------------------------
# 9. EXPORT SCORED CUSTOMER TABLE
# ----------------------------------------------------------------------------

output = df[['customer_id', 'initial_tier', 'acquisition_channel',
             'tenure_months', 'is_churned', 'churn_probability', 'risk_segment']]
output.to_csv('/dbt/churn_predictions.csv', index=False)
print("Scored customer table saved to /dbt/churn_predictions.csv")
print("\nDone.")