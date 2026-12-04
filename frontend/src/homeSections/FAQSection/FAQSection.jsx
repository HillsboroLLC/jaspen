import React, { useState } from 'react';
import { THINKING_POWER_VARIABILITY_NOTE } from '../../shared/billing/thinkingPowerEstimates';
import { useFreePlanCredits } from '../../shared/billing/freePlanCredits';
import CreditsFigure from '../../shared/billing/CreditsFigure';
import './FAQSection.css';

// Content reflects the CURRENT product and pricing (credit-based plans, the
// decision-intelligence methodology). Every answer is grounded in the repo:
// pricing from PricingVariantB, "connectors never gate" from the Constitution
// (Art. 13/14), "you make the call" from Art. 4. Keep answers short and free
// of em dashes.
export default function FAQSection() {
  const freeCredits = <CreditsFigure value={useFreePlanCredits()} />;
  const faqs = [
    {
      q: 'What is Jaspen, exactly?',
      a: <>
        <p>Jaspen is a decision confidence system. Bring a decision, a set of options, or a plan you are preparing to commit to. Jaspen separates evidenced inputs from assumed ones, tells you how much of the decision rests on each, identifies which assumptions could change the recommendation, and shows what evidence would resolve them.</p>
        <p>The record of what you decided, and what happened afterwards, stays yours.</p>
      </>
    },
    {
      q: 'How is this different from ChatGPT, Claude, or Gemini?',
      a: <>
        <p>General-purpose AI can help you think through a question. Jaspen is built to help you make a consequential decision.</p>
        <p>It structures the decision, makes evidence and assumptions visible, surfaces what could change the answer, and preserves the reasoning behind the recommendation so the decision can be understood and revisited later.</p>
      </>
    },
    {
      q: 'What is a credit, and how many will I need?',
      a: <>
        <p>Credits are how Thinking Power usage is measured. Every plan includes a monthly allowance: Free {freeCredits} supports ~1–2 evaluations; Starter 1,000 supports ~5–8 evaluations; Essential 7,000 supports ~40–55 evaluations; Team 29,000 shared supports ~165–230 evaluations; and Business 80,000 shared supports ~455–640 evaluations.</p>
        <p>These ranges are approximate, not guaranteed. {THINKING_POWER_VARIABILITY_NOTE} You can top up any time.</p>
      </>
    },
    {
      q: 'Do I have to connect Salesforce, Snowflake, or Jira to use it?',
      a: <>
        <p>No. You can get decision value from Jaspen before connecting a single system.</p>
        <p>Start with the information you already have. Jaspen helps you structure the decision, examine the evidence and assumptions behind it, and see what could strengthen the recommendation. Connecting data does not unlock the product, and you are never blocked from a decision for lack of a connector.</p>
      </>
    },
    {
      q: 'Is the Free plan just a trial?',
      a: <>
        <p>No. Free is a real plan with {freeCredits} credits every month, not a countdown. Based on representative workflow testing, that supports approximately 1–2 evaluations. Actual usage varies.</p>
      </>
    },
    {
      q: 'How does Jaspen choose the right AI model?',
      a: <>
        <p>You do not need to choose one. Jaspen evaluates the work each request requires and automatically selects the appropriate reasoning depth.</p>
        <p>Your plan does not determine answer quality. Credits are based on the provider cost of the successful result.</p>
      </>
    },
    {
      q: 'Does Jaspen make the decision for me?',
      a: <>
        <p>No, and it is designed not to. Jaspen prepares the decision, meaning the evidence, the trade-offs, and a recommendation you can inspect. You make the call.</p>
        <p>It will also tell you honestly when an option is weak instead of talking you into it.</p>
      </>
    },
    {
      q: 'Who is Jaspen for?',
      a: <>
        <p>People who own hard, cross-functional calls and have to defend them: operators, strategy and transformation leads, project managers, founders, and consultants.</p>
        <p>The same method works for an individual choice or a boardroom portfolio without changing how it thinks.</p>
      </>
    },
    {
      q: 'What is the difference between Team, Business, and Enterprise?',
      a: <><p>Team supports a small collaborative group. Business is a self-service plan for one workspace with five included seats and no more than 10 total users. Enterprise is for multi-team deployments or organizations that need advanced administration, integrations, security review, procurement, or negotiated support.</p><p>Company size alone does not require Enterprise. A small team inside a large company can still use Business when its needs fit.</p></>
    },
    {
      q: 'Can I add seats to Business?',
      a: <><p>Yes. Business includes five seats, and the organization owner can purchase up to five additional Business Seats from the Seats section of the billing account menu. Business supports a maximum of 10 total users; contact Sales if you need more.</p></>
    },
    {
      q: 'How does Enterprise pricing work?',
      a: <><p>Enterprise uses a custom annual agreement based on deployment size, teams, usage, administration, integrations, security, support, and contractual scope. The calculator provides an indicative planning range, not a final quote.</p></>
    },
    {
      q: 'What does the calculator’s investment equivalent mean?',
      a: <><p>It converts the indicative annual investment into minutes of leadership time per participant using the hourly-cost assumption you provide or accept. It is a way to understand scale, not a prediction of savings, time saved, ROI, or business outcomes.</p></>
    },
    {
      q: 'How do I contact Enterprise Sales?',
      a: <><p>Complete the Enterprise Investment Calculator and submit the optional contact form after viewing your result. Your estimate and deployment context will be routed securely to sales@jaspen.ai without subscribing you to marketing emails.</p></>
    },
    {
      q: 'Can I cancel or change plans anytime?',
      a: <>
        <p>Yes. You can upgrade, downgrade, or cancel your subscription at any time from your Account settings.</p>
      </>
    },
  ];

  const [open, setOpen] = useState(null);

  return (
    <section className="faq" id="faq">
      <div className="container">
        <h2>Frequently Asked Questions</h2>
        <div className="faq-container">
          {faqs.map((f, i) => (
            <div className="faq-item" key={i}>
              <button
                className={`faq-question${open === i ? ' active' : ''}`}
                onClick={() => setOpen(open === i ? null : i)}
              >
                {f.q} <i className="fas fa-chevron-down faq-icon"></i>
              </button>

              <div className={`faq-answer${open === i ? ' active' : ''}`}>
                <div className="faq-answer-inner">
                  {f.a}
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
