// Monthly cost budget for the environment's resource group, with alerts on actual and
// forecast spend. Alerts notify; they never stop or scale down anything (patient-flow
// tooling should not switch itself off for cost reasons; that is a human decision).
param budgetName string
@description('Monthly budget in the billing currency.')
param amount int
@description('Who gets the alerts. Use a team distribution list, not individuals.')
param contactEmails array
@description('Optional action group (e.g. a Teams/on-call webhook).')
param actionGroupId string = ''
@description('First day of the current month, yyyy-MM-01. Budgets cannot start in the past month.')
param startDate string

var groups = empty(actionGroupId) ? [] : [ actionGroupId ]

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: budgetName
  properties: {
    category: 'Cost'
    amount: amount
    timeGrain: 'Monthly'
    timePeriod: { startDate: startDate }
    notifications: {
      actual50: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 50
        thresholdType: 'Actual'
        contactEmails: contactEmails
        contactGroups: groups
      }
      actual80: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 80
        thresholdType: 'Actual'
        contactEmails: contactEmails
        contactGroups: groups
      }
      actual100: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 100
        thresholdType: 'Actual'
        contactEmails: contactEmails
        contactGroups: groups
      }
      forecast100: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 100
        thresholdType: 'Forecasted'
        contactEmails: contactEmails
        contactGroups: groups
      }
    }
  }
}
