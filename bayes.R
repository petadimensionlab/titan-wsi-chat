# Inputs are validated numeric matrices with internal sample and type names.
suppressPackageStartupMessages(library(BayesPrism))
read_matrix <- function(path) {
    t(as.matrix(read.csv(path, row.names=1, check.names=FALSE)))
}
reference <- read_matrix("reference.csv")
mixture <- read_matrix("bulk.csv")
types <- rownames(reference)
set.seed(42)
prism <- new.prism(reference=reference, input.type="GEP",
                   cell.type.labels=types, cell.state.labels=types,
                   key=NULL, mixture=mixture)
bp <- run.prism(prism=prism, n.cores=1, update.gibbs=FALSE)
theta <- get.fraction(bp, which.theta="first", state.or.type="type")
write.csv(theta[,types,drop=FALSE], "fractions.csv")
args <- commandArgs(trailingOnly=TRUE)
expression <- get.exp(bp, state.or.type="type", cell.name=args[1])
if (is.matrix(expression)) expression <- expression[args[2],]
write.csv(data.frame(count=expression), "expression.csv")
