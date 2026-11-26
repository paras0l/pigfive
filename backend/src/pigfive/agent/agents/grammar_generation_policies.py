"""Reviewed high-frequency policies for the grammar curriculum Agent."""

from pigfive.agent.agents.grammar_generation_policies_advanced import (
    ADVANCED_GENERATION_POLICIES,
)
from pigfive.agent.agents.grammar_generation_policy import GrammarGenerationPolicy
from pigfive.reading.grammar_challenge import GrammarTaskKind
from pigfive.reading.grammar_ontology import GrammarFacet

FOUNDATION_GENERATION_POLICIES: tuple[GrammarGenerationPolicy, ...] = (
    GrammarGenerationPolicy(
        construction_id="clause.adverbial.concession.although.v1",
        canonical_anchor="Although",
        replacement_anchor="Whenever",
        discourse_target="concession",
        target_facets=(GrammarFacet.MEANING, GrammarFacet.USE),
        task_strategies=(
            GrammarTaskKind.RELATION_CHOICE,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of recognizing and transferring counter-expectation.",
        fallback_sentence=(
            "Although the first explanation seems natural, one member checks the evidence "
            "and notices a condition that everyone else has ignored."
        ),
        priority=10,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.adverbial.cause.because.v1",
        canonical_anchor="Because",
        replacement_anchor="Despite",
        discourse_target="cause",
        target_facets=(GrammarFacet.MEANING, GrammarFacet.USE),
        task_strategies=(
            GrammarTaskKind.RELATION_CHOICE,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of distinguishing cause from concession and support.",
        fallback_sentence=(
            "Because the first explanation depends on incomplete evidence, one member checks "
            "the source before the team changes its plan."
        ),
        priority=20,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.adverbial.time.when.v1",
        canonical_anchor="When",
        replacement_anchor="Once",
        discourse_target="time",
        target_facets=(GrammarFacet.MEANING,),
        task_strategies=(
            GrammarTaskKind.RELATION_CHOICE,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of recovering temporal ordering from a subordinate clause.",
        fallback_sentence=(
            "When the early result appears convincing, one member checks the source before "
            "the team changes its plan."
        ),
        priority=30,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.adverbial.condition.if.v1",
        canonical_anchor="If",
        replacement_anchor="As",
        discourse_target="condition",
        target_facets=(GrammarFacet.MEANING, GrammarFacet.USE),
        task_strategies=(
            GrammarTaskKind.RELATION_CHOICE,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of distinguishing a condition from its consequence.",
        fallback_sentence=(
            "If the early result rests on incomplete evidence, the team checks the source "
            "before changing its plan."
        ),
        priority=40,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.relative.defining.v1",
        canonical_anchor="which",
        replacement_anchor="where",
        discourse_target="reference_restriction",
        target_facets=(GrammarFacet.FORM, GrammarFacet.MEANING),
        task_strategies=(
            GrammarTaskKind.IDENTIFY_SPAN,
            GrammarTaskKind.CORRECT_FORM,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of locating the antecedent and recovering the relative role.",
        fallback_sentence=(
            "The team reviews the early result, which depends on evidence that one member "
            "has not yet verified."
        ),
        priority=50,
        imported_article_safe=False,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.nominal.that.v1",
        canonical_anchor="that",
        replacement_anchor="what",
        discourse_target="proposition_packaging",
        target_facets=(GrammarFacet.FORM, GrammarFacet.MEANING),
        task_strategies=(
            GrammarTaskKind.IDENTIFY_SPAN,
            GrammarTaskKind.CORRECT_FORM,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of identifying the proposition packaged as a nominal role.",
        fallback_sentence=(
            "One member notices that the early result depends on evidence the team has not "
            "yet verified."
        ),
        priority=60,
        imported_article_safe=False,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.adverbial.concession.even_though.v1",
        canonical_anchor="Even though",
        replacement_anchor="Because",
        discourse_target="strong_concession",
        target_facets=(GrammarFacet.MEANING, GrammarFacet.USE),
        task_strategies=(
            GrammarTaskKind.RELATION_CHOICE,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of interpreting an explicitly strengthened concession.",
        fallback_sentence=(
            "Even though the early result appears convincing, the team checks the source "
            "before accepting the explanation."
        ),
        priority=70,
    ),
    GrammarGenerationPolicy(
        construction_id="phrase.adverbial.concession.despite.v1",
        canonical_anchor="Despite",
        replacement_anchor="Because",
        discourse_target="nominal_concession",
        target_facets=(GrammarFacet.FORM, GrammarFacet.MEANING),
        task_strategies=(
            GrammarTaskKind.IDENTIFY_SPAN,
            GrammarTaskKind.RELATION_CHOICE,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of distinguishing a prepositional concession from a clause.",
        fallback_sentence=(
            "Despite the promising early result, the team checks the source before accepting "
            "the explanation."
        ),
        priority=80,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.nominal.whether_if.v1",
        canonical_anchor="whether",
        replacement_anchor="because",
        discourse_target="embedded_alternative",
        target_facets=(GrammarFacet.FORM, GrammarFacet.MEANING),
        task_strategies=(
            GrammarTaskKind.IDENTIFY_SPAN,
            GrammarTaskKind.RELATION_CHOICE,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of recognizing an embedded unresolved alternative.",
        fallback_sentence=(
            "The team asks whether the early result still holds under the changed condition."
        ),
        priority=90,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.adverbial.comparison.than.v1",
        canonical_anchor="than",
        replacement_anchor="when",
        discourse_target="comparison_standard",
        target_facets=(GrammarFacet.FORM, GrammarFacet.MEANING),
        task_strategies=(
            GrammarTaskKind.IDENTIFY_SPAN,
            GrammarTaskKind.RECONSTRUCT,
            GrammarTaskKind.RELATION_CHOICE,
        ),
        learner_gap="Needs evidence of recovering the comparison standard and omitted material.",
        fallback_sentence=(
            "The early result appears more convincing than the later source check permits."
        ),
        priority=100,
    ),
    GrammarGenerationPolicy(
        construction_id="sentence.information.inversion.negative.v1",
        canonical_anchor="Rarely",
        replacement_anchor="Often",
        discourse_target="negative_inversion_emphasis",
        target_facets=(GrammarFacet.FORM, GrammarFacet.USE),
        task_strategies=(
            GrammarTaskKind.RECONSTRUCT,
            GrammarTaskKind.IDENTIFY_SPAN,
        ),
        learner_gap="Needs evidence of restoring inversion triggered by a fronted negative.",
        fallback_sentence=(
            "Rarely does the team accept an early explanation without checking its source."
        ),
        priority=110,
        imported_article_safe=False,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.adverbial.purpose.so_that.v1",
        canonical_anchor="so that",
        replacement_anchor="because",
        discourse_target="purpose",
        target_facets=(GrammarFacet.MEANING, GrammarFacet.USE),
        task_strategies=(
            GrammarTaskKind.RELATION_CHOICE,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of distinguishing an intended purpose from a cause or result.",
        fallback_sentence=(
            "The team checks the source so that its final claim rests on verified evidence."
        ),
        priority=120,
    ),
    GrammarGenerationPolicy(
        construction_id="verb.aspect.perfect.v1",
        canonical_anchor="has changed",
        replacement_anchor="is changing",
        discourse_target="prior_relevance",
        target_facets=(GrammarFacet.FORM, GrammarFacet.USE),
        task_strategies=(
            GrammarTaskKind.IDENTIFY_SPAN,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of linking a prior change to the current reference point.",
        fallback_sentence=(
            "The team has changed its plan after comparing the early result with the source."
        ),
        priority=130,
    ),
    GrammarGenerationPolicy(
        construction_id="verb.voice.passive.v1",
        canonical_anchor="was verified",
        replacement_anchor="seemed valid",
        discourse_target="passive_information_focus",
        target_facets=(GrammarFacet.FORM, GrammarFacet.USE),
        task_strategies=(
            GrammarTaskKind.IDENTIFY_SPAN,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of recovering the event and participant roles in a passive.",
        fallback_sentence=(
            "The early result was verified by a second reader before the team accepted it."
        ),
        priority=140,
    ),
    GrammarGenerationPolicy(
        construction_id="nonfinite.participle.ed.relative.v1",
        canonical_anchor="supported by",
        replacement_anchor="based upon",
        discourse_target="reduced_relative_modification",
        target_facets=(GrammarFacet.FORM, GrammarFacet.MEANING),
        task_strategies=(
            GrammarTaskKind.IDENTIFY_SPAN,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of expanding an -ed modifier into its relative-clause meaning.",
        fallback_sentence=(
            "The conclusion supported by two independent sources becomes the team's final claim."
        ),
        priority=150,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.adverbial.result.so_that.v1",
        canonical_anchor="so convincing that",
        replacement_anchor="too uncertain for",
        discourse_target="result",
        target_facets=(GrammarFacet.MEANING, GrammarFacet.USE),
        task_strategies=(
            GrammarTaskKind.RELATION_CHOICE,
            GrammarTaskKind.RECONSTRUCT,
        ),
        learner_gap="Needs evidence of distinguishing a resulting degree from an intended purpose.",
        fallback_sentence=(
            "The early result was so convincing that the team nearly accepted it without review."
        ),
        priority=160,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.adverbial.condition.counterfactual.v1",
        canonical_anchor="Had the team",
        replacement_anchor="When the team",
        discourse_target="counterfactual_condition",
        target_facets=(GrammarFacet.FORM, GrammarFacet.MEANING),
        task_strategies=(
            GrammarTaskKind.RECONSTRUCT,
            GrammarTaskKind.RELATION_CHOICE,
        ),
        learner_gap="Needs evidence of restoring the omitted if and unreal condition.",
        fallback_sentence=(
            "Had the team accepted the first explanation, it would have missed the source error."
        ),
        priority=170,
    ),
    GrammarGenerationPolicy(
        construction_id="nonfinite.infinitive.purpose.v1",
        canonical_anchor="to verify",
        replacement_anchor="for checking",
        discourse_target="infinitive_purpose",
        target_facets=(GrammarFacet.MEANING, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.RECONSTRUCT,),
        learner_gap="Needs evidence of identifying the purpose contributed by an infinitive.",
        fallback_sentence="One member reopens the source to verify the team's early conclusion.",
        priority=180,
        imported_article_safe=False,
    ),
    GrammarGenerationPolicy(
        construction_id="nonfinite.participle.ing.adjunct.v1",
        canonical_anchor="Checking the source",
        replacement_anchor="After a review",
        discourse_target="participial_circumstance",
        target_facets=(GrammarFacet.FORM, GrammarFacet.MEANING),
        task_strategies=(
            GrammarTaskKind.RECONSTRUCT,
            GrammarTaskKind.IDENTIFY_SPAN,
        ),
        learner_gap="Needs evidence of recovering the subject and relation of an -ing adjunct.",
        fallback_sentence=(
            "Checking the source, one member discovers a condition omitted from the summary."
        ),
        priority=190,
        imported_article_safe=False,
    ),
    GrammarGenerationPolicy(
        construction_id="sentence.information.cleft_it.v1",
        canonical_anchor="It was the source that",
        replacement_anchor="The source alone showed",
        discourse_target="cleft_focus",
        target_facets=(GrammarFacet.FORM, GrammarFacet.USE),
        task_strategies=(
            GrammarTaskKind.RECONSTRUCT,
            GrammarTaskKind.IDENTIFY_SPAN,
        ),
        learner_gap="Needs evidence of recovering the focused constituent in an it-cleft.",
        fallback_sentence=(
            "It was the source that revealed the condition missing from the early explanation."
        ),
        priority=200,
    ),
    GrammarGenerationPolicy(
        construction_id="sentence.core.subject_verb_agreement.v1",
        canonical_anchor="evidence supports",
        replacement_anchor="evidence support",
        discourse_target="subject_verb_agreement",
        target_facets=(GrammarFacet.FORM,),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of matching a finite verb with its true subject head.",
        fallback_sentence="The evidence supports a cautious revision of the team's first claim.",
        priority=210,
    ),
    GrammarGenerationPolicy(
        construction_id="verb.modal.bare_infinitive.v1",
        canonical_anchor="must verify",
        replacement_anchor="must verifies",
        discourse_target="modal_bare_infinitive",
        target_facets=(GrammarFacet.FORM, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of restoring a bare infinitive after a modal auxiliary.",
        fallback_sentence="The team must verify the source before accepting the early result.",
        priority=220,
    ),
    GrammarGenerationPolicy(
        construction_id="verb.aspect.progressive.v1",
        canonical_anchor="is checking",
        replacement_anchor="has checked",
        discourse_target="progressive_viewpoint",
        target_facets=(GrammarFacet.FORM, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of interpreting an event as ongoing at a reference point.",
        fallback_sentence="One member is checking the source while the others revise the summary.",
        priority=230,
    ),
    GrammarGenerationPolicy(
        construction_id="verb.negation.scope.v1",
        canonical_anchor="not necessarily",
        replacement_anchor="never clearly",
        discourse_target="negation_scope",
        target_facets=(GrammarFacet.MEANING, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.RELATION_CHOICE, GrammarTaskKind.RECONSTRUCT),
        learner_gap=(
            "Needs evidence of identifying what a qualified negation does and does not deny."
        ),
        fallback_sentence="The early result is not necessarily reliable in the changed condition.",
        priority=240,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.coordinate.additive.and.v1",
        canonical_anchor="and the team",
        replacement_anchor="while a team",
        discourse_target="addition",
        target_facets=(GrammarFacet.MEANING, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.RELATION_CHOICE, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of recovering the parallel propositions joined additively.",
        fallback_sentence="One member checks the source, and the team revises its final claim.",
        priority=250,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.coordinate.contrast.but.v1",
        canonical_anchor="but the team",
        replacement_anchor="and the group",
        discourse_target="contrast",
        target_facets=(GrammarFacet.MEANING, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.RELATION_CHOICE, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of explaining the expectation redirected by but.",
        fallback_sentence="The result appears convincing, but the team still checks the source.",
        priority=260,
    ),
    GrammarGenerationPolicy(
        construction_id="sentence.extraposition.it.v1",
        canonical_anchor="It is important to",
        replacement_anchor="The key task is to",
        discourse_target="extraposed_evaluation",
        target_facets=(GrammarFacet.FORM, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.RECONSTRUCT, GrammarTaskKind.IDENTIFY_SPAN),
        learner_gap="Needs evidence of recovering the postponed content licensed by dummy it.",
        fallback_sentence="It is important to separate the verified source from the early claim.",
        priority=270,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.nominal.wh.v1",
        canonical_anchor="what the evidence shows",
        replacement_anchor="which evidence appears",
        discourse_target="embedded_wh_content",
        target_facets=(GrammarFacet.FORM, GrammarFacet.MEANING),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of treating an embedded wh clause as a nominal participant.",
        fallback_sentence="The team records what the evidence shows before revising its claim.",
        priority=280,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.relative.nondefining.v1",
        canonical_anchor="which the team reviews",
        replacement_anchor="that the group checks",
        discourse_target="nonrestrictive_comment",
        target_facets=(GrammarFacet.FORM, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of separating a nonrestrictive comment from identification.",
        fallback_sentence="The source, which the team reviews, reveals an omitted condition.",
        priority=290,
        imported_article_safe=False,
    ),
    GrammarGenerationPolicy(
        construction_id="sentence.parallel.coordination.v1",
        canonical_anchor="checks the source and tests the claim",
        replacement_anchor="checks the source before testing claims",
        discourse_target="parallel_coordination",
        target_facets=(GrammarFacet.FORM, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of recovering shared structure across coordinated predicates.",
        fallback_sentence="The team checks the source and tests the claim before publication.",
        priority=300,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.main.finite.v1",
        canonical_anchor="The team revises its final claim",
        replacement_anchor="The team is revising the final claim",
        discourse_target="main_assertion",
        target_facets=(GrammarFacet.FORM, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of locating the finite clause carrying the main assertion.",
        fallback_sentence="The team revises its final claim after checking the source.",
        priority=310,
        imported_article_safe=False,
    ),
    GrammarGenerationPolicy(
        construction_id="phrase.word_class.selection.v1",
        canonical_anchor="careful",
        replacement_anchor="carefully",
        discourse_target="adjective_slot",
        target_facets=(GrammarFacet.FORM,),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of selecting an adjective for a nominal modifier slot.",
        fallback_sentence="A careful review reveals the condition omitted from the summary.",
        priority=320,
        imported_article_safe=False,
    ),
    GrammarGenerationPolicy(
        construction_id="phrase.modifier.form.v1",
        canonical_anchor="carefully checks",
        replacement_anchor="careful checks",
        discourse_target="adverbial_modifier_form",
        target_facets=(GrammarFacet.FORM,),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of matching modifier form to a verbal head.",
        fallback_sentence=(
            "One member carefully checks the source before the team revises its claim."
        ),
        priority=330,
        imported_article_safe=False,
    ),
    GrammarGenerationPolicy(
        construction_id="verb.finite.tense_form.v1",
        canonical_anchor="reviewed the source",
        replacement_anchor="reviews the source",
        discourse_target="past_finite_event",
        target_facets=(GrammarFacet.FORM, GrammarFacet.MEANING),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of locating a finite past form and its reference event.",
        fallback_sentence="The team reviewed the source before revising its early conclusion.",
        priority=340,
    ),
    GrammarGenerationPolicy(
        construction_id="discourse.reference.pronoun_chain.v1",
        canonical_anchor="the team accepts it",
        replacement_anchor="the team accepts this",
        discourse_target="pronoun_reference_chain",
        target_facets=(GrammarFacet.MEANING, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.RECONSTRUCT,),
        learner_gap="Needs evidence of linking a pronoun to its supported discourse antecedent.",
        fallback_sentence="A second reader verifies the result before the team accepts it.",
        priority=350,
        imported_article_safe=False,
    ),
    GrammarGenerationPolicy(
        construction_id="clause.embedded.boundary.v1",
        canonical_anchor="the team knows that",
        replacement_anchor="the team knows why",
        discourse_target="embedded_clause_boundary",
        target_facets=(GrammarFacet.FORM, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of separating embedded content from the host assertion.",
        fallback_sentence=(
            "After the review, the team knows that the first summary omitted a condition."
        ),
        priority=360,
    ),
    GrammarGenerationPolicy(
        construction_id="phrase.noun.head.v1",
        canonical_anchor="claim",
        replacement_anchor="claims",
        discourse_target="noun_phrase_head",
        target_facets=(GrammarFacet.FORM,),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of locating the head that controls a dense noun phrase.",
        fallback_sentence="The central claim in the revised summary remains provisional.",
        priority=370,
        imported_article_safe=False,
    ),
    GrammarGenerationPolicy(
        construction_id="phrase.apposition.v1",
        canonical_anchor="a cautious reader",
        replacement_anchor="one careful review",
        discourse_target="appositive_identification",
        target_facets=(GrammarFacet.FORM, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of bracketing a nominal that renames another participant.",
        fallback_sentence="One member, a cautious reader, reopens the source before discussion.",
        priority=380,
        imported_article_safe=False,
    ),
    GrammarGenerationPolicy(
        construction_id="sentence.parenthetical.v1",
        canonical_anchor="however",
        replacement_anchor="instead",
        discourse_target="parenthetical_comment",
        target_facets=(GrammarFacet.FORM, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.IDENTIFY_SPAN, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of bracketing an interrupting comment from the host clause.",
        fallback_sentence="The team, however, checks the source before accepting the result.",
        priority=390,
        imported_article_safe=False,
    ),
    GrammarGenerationPolicy(
        construction_id="discourse.connector.logical.v1",
        canonical_anchor="Therefore",
        replacement_anchor="Meanwhile",
        discourse_target="logical_consequence_connector",
        target_facets=(GrammarFacet.MEANING, GrammarFacet.USE),
        task_strategies=(GrammarTaskKind.RELATION_CHOICE, GrammarTaskKind.RECONSTRUCT),
        learner_gap="Needs evidence of connecting a conclusion to its preceding support.",
        fallback_sentence="Therefore, the team revises its claim after the source check.",
        priority=400,
    ),
)


GENERATION_POLICIES = FOUNDATION_GENERATION_POLICIES + ADVANCED_GENERATION_POLICIES
